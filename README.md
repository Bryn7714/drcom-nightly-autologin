# Dr.COM ePortal Auto Login

一个只依赖 Python 标准库的 Dr.COM / ePortal 校园网自动登录工具。提供命令行脚本、示例配置和 Windows 计划任务安装脚本。

> 仅用于你本人拥有或获授权的账号，并请遵守所在学校的网络使用规定。不同学校的 Dr.COM 版本、字段和运营商后缀可能不同。

## 灵感来源与参考项目

本项目是受以下公开项目启发的个人组合版，独立实现，不是任何项目的官方分支，也不宣称功能或创意为全网首发。下面只提供项目链接和功能说明；如你需要持续断线重连、图形化配置或多平台客户端，建议直接使用对应项目。

| 参考项目 | 它做了什么 | 与本项目的差异 |
|---|---|---|
| [qs0712/drcom-eportal-autologin](https://github.com/qs0712/drcom-eportal-autologin) | 纯 PowerShell 的 Windows 开机自启、断线自动重连、部署与诊断脚本。 | 本项目使用 Python 标准库，侧重单次执行、计划任务和停跑日期配置。 |
| [bisy-bug/campus-net-keeper](https://github.com/bisy-bug/campus-net-keeper) | Windows 单文件 Python、Tkinter 配置页、门户探测、Windows DPAPI 保存密码、持续监控。 | 本项目公开版是较小的命令行工具，不使用图形界面或第三方包，凭据由本地配置或环境变量提供。 |
| [Arran-Pi/network-auto-login](https://github.com/Arran-Pi/network-auto-login) | Python 3.10+、可配置门户地址与登录地址、Windows 计划任务、断线监控。 | 本项目直接请求 ePortal JSONP，不启动 Chromium，也不依赖第三方 Python 包。 |
| [Jiangyu0911/campus-net-auto-login](https://github.com/Jiangyu0911/campus-net-auto-login) | Android、Windows、OpenWrt、Termux 多平台实现及协议说明。 | 本项目只提供 Python 命令行脚本；具体接口字段因学校而异。 |
| [ScriptCat「Drcom 智能登录监听系统」](https://scriptcat.org/zh-CN/script-show-page/3073) | 运行在浏览器里的用户脚本，辅助监听/完成 Drcom 登录。 | 本项目是独立的 OS 级命令行工具，不依赖浏览器页面常驻。 |

## 功能

- 先查询门户状态：**已在线不重复登录**；不在校园网时安静退出。
- 离线时按 `login_method=1` 的 ePortal 流程登录，运营商后缀可改。
- 每次提交后再次核对门户状态，只有 `result=1` 且 `uid` 等于完整登录账号才算成功。
- **注销后再重试**：一次登录未确认成功时，先请求同一个门户的注销接口；在线时会清算当前会话，已经离线时返回注销失败也不会阻断下一次登录。确认离线后才会提交下一次登录。
- 默认最多两次提交（`max_login_attempts: 2`），首次成功就停止。
- 支持日期停跑区间 `blackout_periods`，起止日期都包含。
- 提供 Windows 计划任务安装脚本，可选睡眠唤醒、错过补跑、电池运行和单实例。
- 日志不写出密码；不记录完整请求 URL。
- 门户地址、端口、路径、账号、后缀、终端 MAC、AC 参数、超时和重试次数都在配置中。

## 工作原理

脚本复现 Dr.COM ePortal 网页前端的 JSONP 请求：

1. `GET <status_url>?callback=...`，解析 `result`、`uid`、`v4ip`/`v46ip`/`ss5` 等字段。
2. 若离线，`GET <login_url>?...&login_method=1&user_account=<前缀+账号+后缀>&user_password=<密码>&wlan_user_ip=<本机IP>&...`。
3. 轮询状态，`result=1` 且 `uid` 等于完整登录账号才算成功。
4. 若一次尝试未被确认且还有剩余次数：请求 `GET <logout_url>?callback=...`。**在线时会清算会话；已离线时可能返回“Radius注销失败”，此时仍允许继续。** 确认状态已离线后，再提交下一次登录。
5. 再次核验；到达 `max_login_attempts` 仍未成功则返回退出码 1。

不同学校或校区可能使用不同 Dr.COM 版本；请先运行 `--status`，并用浏览器开发者工具核对自己的请求字段。

## 环境要求

- Python 3.10 或更高版本（只使用标准库，不需要 `pip install`）。
- Windows 计划任务安装脚本需要 Windows PowerShell 5.1。
- 只有连接到学校网络时才能访问门户地址；没有校园网连接时，脚本会记录“不在校园网”并以成功码退出。

## 快速开始

```powershell
git clone <替换成你的仓库地址>
cd drcom-nightly-autologin
Copy-Item config.example.json config.json
notepad config.json
```

至少修改：

```json
{
  "portal_address": "http://你的校园网门户地址",
  "account": "你的账号",
  "password": "你的密码",
  "account_suffix": ""
}
```

运营商后缀按学校实际填写；部分学校不需要后缀，就留空。也可以先通过浏览器 F12 → Network 查看实际登录请求中的 URL、端口、路径和参数。

先只检查状态（不会登录或注销）：

```powershell
python .\drcom_autologin.py --status
```

离线时执行一次自动登录：

```powershell
python .\drcom_autologin.py
```

> `config.json` 已在 `.gitignore` 中，**绝对不要提交到 GitHub**。不想把密码写入本地配置时，可以把 `password` 留空并设置环境变量 `DRCOM_PASSWORD`；环境变量优先于配置里的密码。

## 配置项

| 字段 | 默认值 | 说明 |
|---|---:|---|
| `portal_address` | 无，必填 | 门户协议和主机，如 `http://192.0.2.10`。修改学校时通常先改这里；不用带路径。 |
| `login_port` | `801` | ePortal 登录服务端口，以学校实际为准。 |
| `login_path` | `/eportal/portal/login` | 登录路径。 |
| `login_url` | `""` | 完整登录地址覆盖项；非空时优先。 |
| `logout_path` | `/eportal/portal/logout` | 同门户注销路径；默认沿用 `login_url` 的 scheme 和 host:port。 |
| `logout_url` | `""` | 完整注销地址覆盖项；非空时优先。 |
| `status_port` | `80` | 状态查询端口。 |
| `status_path` | `/drcom/chkstatus` | 状态路径。 |
| `status_url` | `""` | 完整状态地址覆盖项；非空时优先。 |
| `account` | 无，必填 | 学号/账号。 |
| `account_prefix` | `""` | 有的门户需要额外前缀；无则留空。 |
| `account_suffix` | `""` | 运营商后缀，按学校实际填写；不需要时留空。 |
| `password` | `""` | 本地配置密码；建议用被忽略的本地配置或 `DRCOM_PASSWORD` 环境变量。 |
| `wlan_user_ip` | `""` | 留空时从门户状态中的 `v4ip`/`v46ip`/`ss5` 自动取。 |
| `wlan_user_mac` | `""` | 网卡 MAC，可带或不带 `:` / `-`。离线状态不返回 MAC 时建议填写本机网卡的真实值。 |
| `wlan_ac_ip` / `wlan_ac_name` | `""` | 接入控制器地址/名称，按学校要求填；不要求时留空。 |
| `js_version` | `4.2.1` | 请求里的 `jsVersion`。 |
| `login_method` / `terminal_type` / `lang` | `1` / `1` / `zh-cn` | 登录方式、终端类型、语言；一般无需改。 |
| `extra_login_params` | `{}` | 需要额外提交的登录参数。 |
| `max_login_attempts` | `2` | 一次运行最多提交登录几次；只有未确认成功才重试。 |
| `attempt_delay_seconds` | `1` | 注销确认后、下一次登录前的等待秒数。 |
| `post_login_poll_attempts` | `5` | 每次提交后最多查询几次在线状态。 |
| `post_login_poll_interval_seconds` | `1` | 每次状态查询的间隔。 |
| `logout_poll_attempts` | `5` | 注销后最多查询几次是否已经离线。 |
| `logout_poll_interval_seconds` | `0.5` | 注销后状态查询的间隔。 |
| `reachability_attempts` | `3` | 首次查询不到门户时最多尝试几次。 |
| `reachability_delay_seconds` | `2` | 门户可达性重试间隔。 |
| `request_timeout_seconds` | `8` | 单次 HTTP 请求超时。 |
| `log_file` | `logs/drcom_login.log` | 日志路径；相对路径相对 `config.json` 所在目录。 |
| `blackout_periods` | `[]` | 停跑区间数组，每项含 `name`、`start`、`end`，日期为 ISO 格式且包含首尾两天。 |

日期停跑示例（日期为纯格式示范，请替换为你的实际日期）：

```json
"blackout_periods": [
  {
    "name": "example break",
    "start": "2030-01-01",
    "end": "2030-01-07"
  }
]
```

## Windows 定时任务（可选）

先确认 `python .\drcom_autologin.py --status` 在校园网内可以运行，然后运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install_task.ps1 -At 08:00 -WakeToRun
```

这会创建名为 `DrcomAutoLogin` 的计划任务，使用当前用户的交互式登录会话。脚本会优先用同目录下的 `pythonw.exe` 静默运行。常用选项：

```powershell
# 指定 Python、配置和运行时间（24 小时 HH:mm）
.\install_task.ps1 -PythonPath 'C:\Python312\pythonw.exe' -ConfigPath 'C:\Users\me\secret\config.json' -At 08:00 -WakeToRun

# 删除任务
.\install_task.ps1 -Unregister
```

任务开启了 `StartWhenAvailable`、`AllowStartIfOnBatteries` 和 `MultipleInstances=IgnoreNew`。`-WakeToRun` 只是请求唤醒；如果希望系统在睡眠时允许唤醒，可检查电源策略：

```powershell
powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1
powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1
powercfg /setactive SCHEME_CURRENT
```

现代待机（S0）机器是否在固件层面接受唤醒定时器取决于机型；如果电脑完全关机或注销当前 Windows 用户，任务无法运行。开机或唤醒后 Windows 可按 `StartWhenAvailable` 补跑，以实际日志为准。

## 排错

```powershell
python .\drcom_autologin.py --status
Get-Content .\logs\drcom_login.log -Tail 20
```

日志会出现 `already_online`、`login_succeeded; attempt=1/2`、`login_failed`、`SKIPPED ...` 等状态，以及服务器返回的脱敏错误消息。密码和完整请求 URL 不会写入日志。

- 若服务器返回密码或 LDAP 校验错误：先核对账号、运营商后缀和密码中的标点，不要连续盲试以免触发限制。
- 若登录请求返回 HTTP 404：检查请求字段是否完整，特别是离线状态下的客户端 IP 可能只存在于 `v46ip`，或密码中的特殊字符编码是否与网页请求一致。
- 若门户显示在线但页面打不开：检查系统残留代理、网关劫持或外网是否真的可达。
- 若首次登录未确认成功：脚本会调用同门户注销、确认离线后再尝试一次；如果学校对终端数量有限制，请遵守规定。

## 退出码

| 退出码 | 含义 |
|---:|---|
| 0 | 登录成功、已经在线、停跑日期跳过，或不在校园网/门户不可达 |
| 1 | 实际尝试了登录但最终未确认在线 |
| 2 | 配置或运行参数错误 |

## 验证与边界

- 单元测试共 16 项：`python -m unittest discover -s tests -v`，覆盖首次成功不注销、失败后注销再重试、注销成功/离线注销失败、两次失败后停止、停跑日期边界等。
- 登录协议在 Dr.COM ePortal `login_method=1` 的 JSONP 流程中验证过；不同学校的版本、字段和终端数策略可能不同。
- 本项目不处理验证码、短信认证、扫码认证、多因素登录、一次性 `rcn` 令牌或特殊密码加密。
- 本仓库不包含真实账号、密码、MAC、学校名称或个人日程；所有示例值都是占位或虚构值。请勿在 Issue 中贴真实凭据。
- 请合理设置运行时间，避免高频重试。

## 发布到 GitHub 前

- 只提交示例配置 `config.example.json`，不要提交 `config.json`、日志、`.env`、真实学号、密码、MAC 地址或含个人信息的截图。
- `.gitignore` 已忽略本地配置、日志、密钥目录及 Python 缓存。
- 不要分享浏览器开发者工具里的 Cookie、Token 或带密码 URL。

## License

[MIT](LICENSE)
