# Wafa — AI Agent 数字钱包

> 🌐 语言 / Language: **中文**(本文件) · [English](README.md)

> Wallet for Agent: 一个可供 AI agent 自主使用的 EVM 加密货币钱包,以 Agent Skill 形式分发。

Wafa 让你的 AI agent 拥有自己的加密钱包——创建账户、查询余额、发起 ETH 或 ERC-20(USDC 等)转账。内置策略引擎(单笔/日累计/速率/白名单限额),所有转账在签名前先过策略检查,超限自动拒绝。

## 特性

- 🔑 **创建/导入钱包** — 标准加密 keystore(V3,加固 scrypt N=2¹⁸)存储,密码保护
- 💰 **余额查询** — 原生币(ETH)与 ERC-20 代币(USDC 等)
- 📤 **安全转账** — 本地签名 + 广播,私钥不上 RPC;EIP-1559 费用估算
- 🛡️ **策略引擎** — 单笔限额、日累计、速率限制、收款白名单、用途约束、紧急停止
- 🧭 **安装配置向导** — `wafa setup` 一步步导引:选语言 → 选网络 → 策略预设 → 创建首个钱包
- 🌐 **双语界面** — 默认英文;可通过安装向导、`--lang {en,zh}`、`WAFA_LANG` 或 `config.yaml` 选择中文
- 📝 **防篡改审计** — 每笔操作(含被拒绝的)写入哈希链审计日志;`wafa audit verify` 可检测就地篡改
- 🔒 **输入加固** — 收款地址 EIP-55 校验和强制、金额 `Decimal` 精确换算、地址格式校验先于任何文件访问
- 🔗 **多 EVM 链** — Ethereum / Base / Polygon 及测试网,配置即用
- 🧩 **Agent Skill 形态** — 可下载、安装即用,响应自然语言指令

## 快速开始

### 1. 安装

```bash
# 克隆或下载本仓库
git clone <repo-url> wafa
cd wafa

# 安装依赖(Python 3.10+)
pip install -r scripts/requirements.txt
```

### 2. 作为 Agent Skill 安装

把整个仓库复制到 skill 发现目录:

```bash
# 用户级(所有项目可用)
cp -r . ~/.agents/skills/wafa/

# 或项目级(仅当前项目)
cp -r . .agents/skills/wafa/
```

详见下方 [作为 Skill 使用](#作为-skill-使用)。

### 3. 运行安装配置向导(推荐)

```bash
python scripts/wafa.py setup
```

向导引导完成全新安装所需的一切:

1. **选择语言** — `1. English (default)` / `2. 中文`;选择会保存到 `~/.wafa/config.yaml` 的 `language:` 键
2. **初始化** — 生成 `~/.wafa/` 目录并复制配置模板
3. **选择网络** — 列出主网/测试网,首次使用建议选测试网(如 Base Sepolia)
4. **选择策略预设** — `conservative`(保守)/ `balanced`(均衡)/ `relaxed`(宽松),之后可随时编辑 `~/.wafa/policy.yaml`
5. **创建首个钱包** — 可选;提示设置 keystore 密码
6. **下一步指引** — 水龙头、首次余额查询、首笔测试转账

脚本化 / agent 驱动安装可跳过交互,直接用参数:

```bash
python scripts/wafa.py setup --network base-sepolia --preset conservative --skip-wallet
# 加 --lang zh(setup 与 init 均支持)可输出中文
```

(无参数 + 非交互 stdin ⇒ 安全默认值:测试网 + 保守预设,界面语言英文;已存在的 `policy.yaml` 绝不会被覆盖。)

想手动配置?`python scripts/wafa.py init` 依然可用 —— 只生成目录与配置模板(同样支持 `--lang {en,zh}`)。

### 4. 创建钱包(若向导中跳过)

```bash
python scripts/wafa.py create --label main
# 会提示设置密码(需二次确认)
```

### 5. 查余额

```bash
python scripts/wafa.py balance              # 原生币(ETH)
python scripts/wafa.py balance --token usdc # USDC
```

向生成的地址转入资金后即可看到余额(测试网用水龙头,主网用交易所提币)。

### 6. 转账

```bash
python scripts/wafa.py send 0xRecipient 0.01 --reason "测试转账"
python scripts/wafa.py send 0xRecipient 5 --token usdc --reason "数据购买"
```

转账流程:策略检查 → 输入密码解锁 → 签名广播 → 返回 tx hash。

收款地址会做 EIP-55 校验:混合大小写但校验和不符(典型的"抄错地址"形态)会在签名前直接拒绝。

## 作为 Skill 使用

安装到 skill 目录后,AI agent 会自动发现 `wafa` skill。你可以用自然语言驱动:

- "帮我建个钱包并查余额"
- "我钱包里有多少 USDC?"
- "给 0xABC 转 5 个 USDC,用途是买数据"

Agent 会调用对应的 CLI 命令完成操作。详见 `SKILL.md`。

> **安全提示**:涉及主网真实资金时,先用测试网(Base Sepolia)演练。

## 命令一览

| 命令 | 作用 |
|------|------|
| `setup` | 安装配置向导:选语言 → 选网络 → 策略预设 → 建钱包(支持 `--network/--preset/--skip-wallet/--lang en\|zh`) |
| `init` | 初始化目录与配置(`setup` 的手动替代;支持 `--lang en\|zh`) |
| `create --label <名字>` | 创建新钱包 |
| `import --label <名字>` | 导入已有私钥(私钥从 stdin 读取,绝不走命令行) |
| `list` | 列出本地钱包 |
| `balance [--token usdc]` | 查余额 |
| `send <收款> <金额> [--token usdc] --reason <用途>` | 转账 |
| `policy show` | 查看当前策略与今日花费 |
| `history --limit 20` | 查看审计记录 |
| `audit verify` | 校验审计日志哈希链完整性(检测篡改) |

可选参数:`--chain base-sepolia`(切链)、`--address 0x...`(指定钱包)。

## 配置

两个配置文件,由 `init`/`setup` 从 `config/` 模板复制到 `~/.wafa/`:

- **`config.yaml`** — 链与 RPC、代币地址、交易默认值、界面语言
- **`policy.yaml`** — 支付策略(限额、白名单、速率等)

编辑后即时生效,无需重启。

**界面语言(默认英文 / 中文)**:所有 CLI 输出均为双语。按优先级从高到低:

1. `WAFA_LANG` 环境变量 —— 单次运行覆盖:`WAFA_LANG=zh python scripts/wafa.py balance`
2. `~/.wafa/config.yaml` 的 `language: en|zh` —— 持久生效;由 `setup --lang` / `init --lang` 写入,或手动编辑
3. 均未设置 ⇒ 英文

`setup` 向导交互运行时会首先询问语言;脚本化非交互安装未带 `--lang` 时默认英文。

**私有 RPC 不泄露 API key**:`rpc_url` 支持环境变量展开,密钥不落配置文件:

```yaml
chains:
  base:
    rpc_url: "https://base-mainnet.g.alchemy.com/v2/${ALCHEMY_API_KEY}"
```

```bash
export ALCHEMY_API_KEY=...   # 在 shell/CI 中设置, 不写进 yaml
python scripts/wafa.py balance
```

所有敏感文件(`keystores/`、`config.yaml`、`policy.yaml`、`state.json`、`audit.log`)在 Unix 系统上权限为 `600`/`700`(仅所有者)。

## 项目结构

```
wafa/
├── SKILL.md / SKILL_zh.md        # Skill 指令(英文/中文,Agent 读取)
├── README.md / README_zh.md      # 用户文档(英文/中文; 本文件为中文版)
├── AGENTS.md / AGENTS_zh.md      # 工作区指令(给编码 agent)
├── CONTEXT.md                    # 领域术语表
├── scripts/
│   ├── wafa.py                   # CLI 入口(init/setup/create/import/list/balance/send/policy/history/audit)
│   ├── wallet.py                 # 钱包核心(keystore 加解密、解锁节流)
│   ├── chain.py                  # 链交互(余额/转账、EIP-55 校验、Decimal 金额)
│   ├── erc20.py                  # ERC-20 代币解析
│   ├── policy.py                 # 策略引擎
│   ├── store.py                  # 存储层(路径/配置/状态/审计哈希链)
│   ├── i18n.py                   # 双语消息目录(英文默认, 中文; 最低层)
│   └── requirements.txt          # Python 依赖
├── config/
│   ├── config.example.yaml       # 配置模板
│   └── policy.example.yaml       # 策略模板
├── references/
│   └── security_zh.md            # 进阶安全(按需阅读)
└── tests/                        # pytest 测试套件(隔离 WAFA_HOME)
```

## 安全

- **密钥**:私钥存于加密 V3 keystore(加固 scrypt N=2¹⁸);密码通过交互输入,永不打印/进日志/进命令行。密钥材料以 `bytearray` 持有、用后清零。keystore 文件 `600`,目录 `700`。
- **转账**:签名前强制策略检查,超限拒绝且不解锁。收款地址做 EIP-55 校验和验证(混合大小写 + 校验和不符 ⇒ 拒绝),金额用 `Decimal` 精确换算,nonce 取自 pending 池(agent 连发不撞车)。
- **输入**:钱包地址在任何文件访问前先做格式校验(阻断经 `--address` 的路径穿越)。
- **审计**:所有操作追加到哈希链审计日志 —— `wafa audit verify` 可检测就地篡改/删除/插入。
- **解锁节流**:连续错误密码锁定钱包(默认 5 次 → 5 分钟),被入侵的 agent 无法暴力试密。
- **RPC**:仅本地签名,私钥不离开进程;私有 RPC 的 API key 可经环境变量注入而非写进配置。
- 真实资金请用可信私有 RPC;进阶方案(托管签名器、账户抽象、多签)见 `references/security_zh.md`。

## 相似项目

Wafa 的设计借鉴了这些项目做得好的地方:

- [Foundry `cast wallet`](https://book.getfoundry.sh/reference/cast/cast-wallet) — 加密 keystore CLI 的交互范式;转账前严格的 EIP-55 校验和地址
- [lambdaclass/eth-agent](https://github.com/lambdaclass/eth-agent) — 面向 agent 的钱包:单笔/每小时/每日限额与安全预设
- [Coinbase AgentKit / Agentic Wallets](https://github.com/coinbase/agentkit) — 会话限额与"测试网优先"的密钥隔离
- [Turnkey](https://turnkey.com) — 基于 TEE 的策略门控签名(`references/security_zh.md` 中的托管升级路径)

与托管型 agent 钱包不同,Wafa 把密钥留在运行 agent 的本机 —— 无第三方,取舍详见 `references/security_zh.md`。

## 技术栈

- [eth-account](https://eth-account.readthedocs.io/) — 密钥与签名
- [web3.py](https://web3py.readthedocs.io/) — 链交互
- [PyYAML](https://pyyaml.org/) — 配置解析

## 路线图(后续扩展)

- [ ] 非 EVM 链(Bitcoin / Solana)
- [ ] 托管签名器(Turnkey / Privy / Coinbase AgentKit)
- [ ] 账户抽象(ERC-4337 会话密钥)
- [ ] HTTP 402 / x402 支付协商
- [ ] 多账户组合管理、NFT 查询
