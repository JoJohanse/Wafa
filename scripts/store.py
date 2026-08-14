"""
Wafa 存储层 —— 路径管理、配置读写、状态追踪、审计日志。

所有模块通过本文件获取存储位置与读写状态, 保证跨平台(Windows/Unix)一致。
本模块不涉及任何密钥材料。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

import yaml

# ---------------------------------------------------------------------------
# 路径管理
# ---------------------------------------------------------------------------

# 允许通过环境变量覆盖数据目录(便于测试与多实例)
_WAFA_DIR_ENV = "WAFA_HOME"
_DEFAULT_DIR_NAME = ".wafa"


def _chmod_700(p: Path) -> None:
    """目录权限设为仅所有者可读写执行(700)。Windows 上语义有限, 但无害。"""
    import stat as _stat
    try:
        p.chmod(_stat.S_IRWXU)
    except OSError:
        pass


def wafa_home() -> Path:
    """返回 Wafa 数据根目录(~/.wafa), 不存在则创建。

    目录权限设为 700(仅所有者可进入), 因为内含加密 keystore、
    配置、状态与审计日志, 均为敏感财务数据。
    """
    env = os.environ.get(_WAFA_DIR_ENV)
    home = Path(env) if env else Path.home() / _DEFAULT_DIR_NAME
    home.mkdir(parents=True, exist_ok=True)
    _chmod_700(home)
    return home


def keystores_dir() -> Path:
    d = wafa_home() / "keystores"
    d.mkdir(parents=True, exist_ok=True)
    _chmod_700(d)
    return d


def config_path() -> Path:
    return wafa_home() / "config.yaml"


def policy_path() -> Path:
    return wafa_home() / "policy.yaml"


def state_path() -> Path:
    return wafa_home() / "state.json"


def audit_path() -> Path:
    return wafa_home() / "audit.log"


# 打包时随仓库附带的模板(本文件相对位置: scripts/store.py)
_REPO_ROOT = Path(__file__).resolve().parent.parent
_TEMPLATES = {
    "config": _REPO_ROOT / "config" / "config.example.yaml",
    "policy": _REPO_ROOT / "config" / "policy.example.yaml",
}


def template_path(kind: str) -> Path:
    """返回仓库内附带的配置模板路径。"""
    if kind not in _TEMPLATES:
        raise KeyError(f"未知模板类型: {kind}")
    return _TEMPLATES[kind]


# ---------------------------------------------------------------------------
# 配置读写
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG = {
    "default_chain": "base",
    "chains": {
        "base": {
            "chain_id": 8453,
            "rpc_url": "https://mainnet.base.org",
            "explorer": "https://basescan.org",
            "native_symbol": "ETH",
            "native_decimals": 18,
        }
    },
    "tokens": {},
    "tx_defaults": {"gas_multiplier": 1.1, "receipt_timeout": 120},
}


def load_config() -> dict:
    """加载 config.yaml; 若不存在返回内置默认值, 保证 CLI 不会因缺配置崩溃。"""
    p = config_path()
    if not p.exists():
        return _DEFAULT_CONFIG.copy()
    with open(p, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    # 合并默认值, 保证缺失字段有兜底
    merged = _DEFAULT_CONFIG.copy()
    merged.update(data)
    if "chains" not in data or not data.get("chains"):
        merged["chains"] = _DEFAULT_CONFIG["chains"]
    if "tx_defaults" not in data:
        merged["tx_defaults"] = _DEFAULT_CONFIG["tx_defaults"]
    return merged


# 私有 RPC 的 API key 可通过环境变量注入, 不写进配置文件明文:
#   rpc_url: "https://base-mainnet.g.alchemy.com/v2/${ALCHEMY_API_KEY}"
_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def expand_env_placeholders(value: str) -> str:
    """把字符串中的 ${VAR} 替换为环境变量值; 引用了未设置的变量则抛 ValueError。"""
    def _sub(match: "re.Match[str]") -> str:
        name = match.group(1)
        env_val = os.environ.get(name)
        if env_val is None or not env_val:
            raise ValueError(
                f"配置引用了环境变量 ${{{name}}}, 但它未设置。"
                f" 请 export {name}=... 后重试, 或把完整 rpc_url 写进 config.yaml。"
            )
        return env_val

    return _ENV_PATTERN.sub(_sub, value)


def get_chain_config(config: dict, chain: str | None = None) -> dict:
    """返回指定链的配置; chain 为 None 时用 default_chain。

    rpc_url 中的 ${VAR} 占位符在读取时展开, 让带 API key 的私有 RPC
    无需把密钥明文写进 config.yaml。
    """
    chain = chain or config.get("default_chain", "base")
    chains = config.get("chains", {})
    if chain not in chains:
        raise ValueError(
            f"链 '{chain}' 未在 config.yaml 的 chains 中定义。"
            f" 可用: {list(chains.keys())}"
        )
    cc = dict(chains[chain])
    if "rpc_url" in cc:
        cc["rpc_url"] = expand_env_placeholders(cc["rpc_url"])
    return cc


# ---------------------------------------------------------------------------
# 通用 KV 状态(state.json) —— 原子读写
#
# store 只提供 state.json 的文件 I/O, 不感知其内部结构。
# 计数语义(日累计、速率窗口)归 policy 模块所有, 通过本接口持久化。
# ---------------------------------------------------------------------------

def load_state() -> dict:
    p = state_path()
    if not p.exists():
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(state: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(tmp, p)  # 原子替换
    _chmod_600(p)  # state 含财务行为数据(花费记录/锁定状态), 与审计同级敏感


def save_yaml_atomic(path: Path, text: str) -> None:
    """整文件原子写入 YAML 文本并收紧权限到 600(供 setup 向导写配置用)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    _chmod_600(path)


def set_default_chain(chain: str) -> None:
    """
    把 config.yaml 的 default_chain 改为指定链。

    做行级替换而非 load→dump 整写, 保留用户配置里的全部注释与其他字段。
    文件里没有 default_chain 行时插到开头。
    """
    p = config_path()
    if not p.exists():
        raise FileNotFoundError(f"config.yaml 不存在, 请先运行 init: {p}")
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    replaced = False
    for i, line in enumerate(lines):
        if re.match(r"^\s*default_chain\s*:", line):
            eol = "\n" if line.endswith("\n") else ""
            lines[i] = f"default_chain: {chain}{eol}"
            replaced = True
            break
    if not replaced:
        lines.insert(0, f"default_chain: {chain}\n")
    save_yaml_atomic(p, "".join(lines))


# ---------------------------------------------------------------------------
# 解锁失败节流 —— 防止被入侵的 agent 反复试密码
# 每个钱包地址独立计数: count = 连续失败次数, locked_until = 锁定到期时间戳
# ---------------------------------------------------------------------------

def get_unlock_state(address: str) -> dict:
    """返回某地址的解锁失败状态 {count, locked_until}, 无记录则返回空 dict。"""
    state = load_state()
    return state.get("unlock_failures", {}).get(address.lower(), {})


def record_unlock_failure(address: str, max_attempts: int, lockout_seconds: int) -> tuple[int, float]:
    """
    记录一次解锁失败, 返回 (当前失败计数, 锁定到期时间戳; 0.0 表示未锁定)。
    达到 max_attempts 时开始锁定 lockout_seconds 秒。
    """
    addr = address.lower()
    state = load_state()
    failures = state.setdefault("unlock_failures", {})
    entry = failures.get(addr, {"count": 0, "locked_until": 0.0})
    entry["count"] = entry.get("count", 0) + 1
    if entry["count"] >= max_attempts:
        entry["locked_until"] = time.time() + lockout_seconds
    else:
        entry["locked_until"] = 0.0
    failures[addr] = entry
    save_state(state)
    return entry["count"], entry["locked_until"]


def clear_unlock_failure(address: str) -> None:
    """成功解锁后清零该地址的失败计数(地址归一为小写)。"""
    addr = address.lower()
    state = load_state()
    failures = state.get("unlock_failures", {})
    if addr in failures:
        del failures[addr]
        save_state(state)


def is_unlock_locked(address: str) -> tuple[bool, float]:
    """
    返回 (是否处于锁定期, 锁定剩余秒数)。
    锁定期满则视为未锁定。不主动清理过期状态, 下次失败/成功会自然更新。
    """
    addr = address.lower()
    entry = get_unlock_state(addr)
    locked_until = entry.get("locked_until", 0.0)
    remaining = locked_until - time.time()
    return (remaining > 0), max(0.0, remaining)


# ---------------------------------------------------------------------------
# 审计日志(audit.log) —— JSON Lines, 每行一笔, 带哈希链防篡改
#
# 每条记录含 prev_hash(上一条记录的 hash) 与 hash(本条记录内容的 hash)。
# 任何一条被改/删/插都会让 verify_audit_chain() 在该处报错, 实现"就地篡改可检测"。
# 局限: 链头(首条)没有可信锚点, 攻击者理论上可整体替换整条链——这是防御纵深,
# 不是密码学防伪; 真正的锚点需外存(如定期把链头 hash 写到独立可信位置)。
# ---------------------------------------------------------------------------

# 链头占位: 第一条记录的 prev_hash 指向它
_GENESIS_HASH = "genesis"


def _entry_hash(entry: dict) -> str:
    """对记录内容计算稳定 SHA-256。

    hash 基于记录除 hash 字段之外的全部字段(含 prev_hash), 按 key 排序序列化,
    保证不同进程/平台结果一致。注意: 必须排除 hash 自身, 否则会递归无解。
    """
    content = {k: v for k, v in entry.items() if k != "hash"}
    payload = json.dumps(content, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _last_audit_hash(p: Path) -> str:
    """读取当前 audit.log 最后一条记录的 hash, 无记录则返回 genesis。"""
    if not p.exists():
        return _GENESIS_HASH
    try:
        with open(p, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return _GENESIS_HASH
    # 从末尾找最后一条可解析且含 hash 的记录
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        h = rec.get("hash")
        if h:
            return h
    return _GENESIS_HASH


def append_audit(action: str, **detail) -> None:
    """追加一条审计记录。严禁在 detail 中放入私钥/密码。

    日志文件权限设为 600(仅所有者可读写), 因为日志含地址、金额、用途等
    敏感财务行为, 不应被同机其他用户读取。
    每条记录写入 prev_hash(链向前一条) 与 hash(本条内容), 形成哈希链。
    """
    p = audit_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    prev_hash = _last_audit_hash(p)
    # entry 内容(不含 hash 字段); hash 基于这些内容计算
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
        "action": action,
        **detail,
    }
    entry["prev_hash"] = prev_hash
    entry["hash"] = _entry_hash(entry)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    # 每次写入后收紧权限(首次创建时尤其重要)
    _chmod_600(p)


def verify_audit_chain() -> tuple[bool, int | None, str]:
    """
    校验 audit.log 的哈希链完整性。

    返回 (是否完整, 首个坏处的行号(0-based, None 表示无), 原因)。
    通过: 每条 prev_hash == 上一条 hash, 且每条 hash == 重算结果,
    且首条 prev_hash == "genesis"。
    任何一行被改/删/插都会在对应位置报错。
    """
    p = audit_path()
    if not p.exists():
        return True, None, "日志不存在, 视为完整"
    try:
        with open(p, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError as e:
        return False, None, f"读取失败: {e}"

    prev_hash = _GENESIS_HASH
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            return False, i, f"第{i}行不是合法 JSON"
        # prev_hash 必须衔接
        if rec.get("prev_hash") != prev_hash:
            return False, i, (
                f"第{i}行 prev_hash 断链: 期望 {prev_hash[:12]}..., "
                f"实际 {str(rec.get('prev_hash'))[:12]}..."
            )
        # hash 必须等于内容重算
        stored_hash = rec.get("hash")
        recomputed = _entry_hash(rec)
        if stored_hash != recomputed:
            return False, i, f"第{i}行 hash 与内容不符(被篡改)"
        prev_hash = stored_hash
    return True, None, "链完整"


def _chmod_600(p) -> None:
    """文件权限设为仅所有者可读写。Windows 上语义有限, 但无害。"""
    import stat as _stat
    try:
        p.chmod(_stat.S_IRUSR | _stat.S_IWUSR)
    except OSError:
        pass


def read_audit(limit: int = 20) -> list[dict]:
    """读取最近 N 条审计记录。"""
    p = audit_path()
    if not p.exists():
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    records = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


# ---------------------------------------------------------------------------
# 初始化
# ---------------------------------------------------------------------------

def init_home() -> list[str]:
    """
    初始化 ~/.wafa 目录结构, 从仓库模板复制配置。
    返回创建/跳过的文件描述列表(供 CLI 输出)。
    """
    results = []
    keystores_dir()  # 确保 keystores 目录存在

    for kind, dest in (("config", config_path()), ("policy", policy_path())):
        if dest.exists():
            results.append(f"  已存在, 跳过: {dest}")
            _chmod_600(dest)  # 顺手收紧老安装的权限
        else:
            src = template_path(kind)
            if src.exists():
                with open(src, "r", encoding="utf-8") as f:
                    content = f.read()
                save_yaml_atomic(dest, content)
                results.append(f"  已生成: {dest}")
            else:
                results.append(f"  [警告] 模板缺失, 跳过: {dest}")

    # state.json 与 audit.log 在首次写入时自动创建, 此处不预建
    return results
