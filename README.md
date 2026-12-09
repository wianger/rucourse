# rucourse

> ⚠️ 仅供学习与参考。已有同学因使用自动选课脚本受到处分（包括写检讨）。如果你不理解这个程序在做什么、不能自行判断风险，请不要使用。一切风险由使用者自行承担。

人大自动选课工具，重写自 [panjd123/RUC-CourseSelectionTool](https://github.com/panjd123/RUC-CourseSelectionTool)。它重放你在浏览器里抓到的选课请求，登录由 [`ruclogin`](https://github.com/wianger/ruclogin) 负责。两个仓库都是私有的，先运行 `gh auth setup-git`，`uv` 才能拉取 `ruclogin`。

在 Linux 上开发和测试；代码保留了 macOS 和 Windows 的分支，但没有在这两个平台上跑过。

## 安装

需要 [uv](https://docs.astral.sh/uv/)，不用自己装 Python（要求 3.14 以上，`uv sync` 会自动下载）。

```bash
git clone https://github.com/wianger/rucourse.git
cd rucourse
uv sync
uv run playwright install chromium
uv run rucourse login     # 登录，第一次会问学号和密码
uv run rucourse collect   # 在浏览器里把想选的课各点一次
uv run rucourse run
```

## 命令

```bash
uv run rucourse login      # 登录；第一次会问学号和密码
uv run rucourse collect    # 在浏览器里抓取选课请求，追加到已有列表（--replace 重新开始）
uv run rucourse courses    # 查看课程；courses remove 2 删除第 2 门
uv run rucourse doctor     # 检查配置和登录，和 run 启动前的检查相同
uv run rucourse run        # 开始选课（-y 跳过风险确认）
uv run rucourse notify     # 发一封测试邮件，确认通知设置能用
uv run rucourse paths      # 显示各文件位置
uv run rucourse config     # 查看设置；config set 键 值 修改
```

学号和密码保存在只有你能读写（`0600`）的配置文件里，用 `uv run ruclogin credentials` 修改（用了 `--config-dir 目录` 时要加 `--config-dir 目录/login`）。密码被教务系统拒绝时会自动清除，之后运行 `uv run rucourse login` 就会重新询问。

## 运行方式

- **轮次**：按教务系统的时钟，在每个整点（分钟数能被 `round_interval_minutes` 整除，默认每 5 分钟）前 3 秒到后 7 秒之间发一轮请求，其余时间不发。默认 5 分钟沿用原项目“每五分钟放一次名额”的经验，教务系统没有公布过放名额的时间。每轮默认每秒 6 个，最多 10 个，各门课平均分配。两轮之间只检查一次登录。
- **启动前检查**：`run` 每次启动都会检查，有致命问题（没有保存学号密码、课程列表为空或不完整、学期不在选课期、没有下载 ruclogin 所选的 Playwright 浏览器）就拒绝启动；登录过期或服务器暂时连不上只提示，启动后会自动重新登录、等服务器恢复。确定是检查本身出错时，可加 `--force`。
- **登录失效**：教务系统的登录不到两小时就会过期。一旦请求被告知未登录，程序停下这一轮，自动重新登录（包括识别验证码）。重新登录不成功时发一封邮件，继续运行，之后每轮之间的空闲里再试一次，直到停止时间；恢复后再发一封。只有密码错误、账号被锁定、没有保存学号密码或没有下载浏览器时才停止，因为重试没用。
- **夜间关闭**：有些晚上教务系统 23:00 前后到早上对所有请求都回复 404。程序发现后暂停轮次，每轮只发一个请求探测，有回复就继续，登录过期就先重新登录。
- **选课结束**：教务系统一回复“选课已结束”，程序就停止运行（不再发请求，照常发结束汇总），因为之后的请求都不可能选上。
- **定时运行**：`--from` 和 `--until` 接受 `HH:MM` 或 `YYYY-MM-DD HH:MM`，按本机时钟。

```bash
uv run rucourse run --yes --until 08:00
uv run rucourse run --yes --from 09:00 --until 12:00   # 九点开放选课，08:59:57 发出第一批请求
```

## 设置

设置保存在 `config.toml`（位置见 `rucourse paths`）。

| 键 | 默认 | 含义 |
| --- | --- | --- |
| `requests_per_second` | `6` | 每秒请求数，最多 10。 |
| `round_interval_minutes` | `5` | 轮次间隔（分钟），至少 2，且要能整除 60。 |
| `notify_email` | 关 | 把通知发到这个邮箱，需要同时设置下面三个 `smtp_*`。设为 `off` 关闭。 |
| `smtp_host` | | SMTP 服务器，如 `smtp.qq.com`、`smtp.163.com`。 |
| `smtp_port` | `465` | `465` 用 SSL，`587` 用 STARTTLS。 |
| `smtp_user` | | 发件账号，通常就是收件地址。 |
| `smtp_password` | | QQ 邮箱和 163 填 SMTP 授权码，不是登录密码。 |

邮件通知有这几类：选上课、重新登录失败（每次失效只发一封）和恢复、结束汇总（因错误停止时只发这一封：标题“运行已停止”，整封标红，原因放在最上面）。只含课程名、时间和数量，不含 cookie、token 或请求内容。发送失败只记一条警告，不会让运行停下。

```bash
uv run rucourse config set notify_email you@qq.com
uv run rucourse config set smtp_host smtp.qq.com
uv run rucourse config set smtp_user you@qq.com
uv run rucourse config set smtp_password 你的授权码
uv run rucourse notify                         # 发一封测试邮件
```

## 隐私

所有数据只留在本机。只会连接 `v.ruc.edu.cn`、`jw.ruc.edu.cn` 和你设置的 SMTP 服务器。保存的请求头经过白名单过滤，日志里不写 cookie 和 token。状态目录、cookie 和配置文件都只有本人可读写。

## 开发

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest
```
