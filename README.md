# rucourse

> ⚠️ 仅供学习与参考。已有同学因使用自动选课脚本受到处分（包括写检讨）。如果你不理解这个程序在做什么、不能自行判断风险，请不要使用。一切风险由使用者自行承担。

人大自动选课工具，重写自 [panjd123/RUC-CourseSelectionTool](https://github.com/panjd123/RUC-CourseSelectionTool)。它重放你在浏览器里抓到的选课请求，登录由 [`ruclogin`](https://github.com/wianger/ruclogin) 负责。两个仓库都是私有的，先运行 `gh auth setup-git`，`uv` 才能拉取 `ruclogin`。

在 Linux 上开发和测试；代码保留了 macOS 和 Windows 的分支，但没有在这两个平台上跑过。

## 安装

需要 [uv](https://docs.astral.sh/uv/)，不用自己装 Python（要求 3.12 以上，`uv sync` 会自动下载）。

```bash
git clone https://github.com/wianger/rucourse.git
cd rucourse
uv sync
uv run playwright install chromium
uv run rucourse setup     # 登录、在浏览器里把想选的课各点一次、检查配置
uv run rucourse run
```

## 命令

```bash
uv run rucourse setup      # 第一次使用：依次 login、collect、doctor
uv run rucourse login      # 登录；第一次会问学号和密码
uv run rucourse collect    # 在浏览器里抓取选课请求，追加到已有列表（--replace 重新开始）
uv run rucourse courses    # 查看课程；courses move 2 1 调整顺序，courses remove 2 删除
uv run rucourse doctor     # 离线检查配置还缺什么
uv run rucourse check      # 联网检查登录状态是否有效
uv run rucourse run        # 开始选课（-y 跳过风险确认）
uv run rucourse paths      # 显示各文件位置
uv run rucourse config     # 查看设置；config set 键 值 修改
```

学号和密码保存在只有你能读写（`0600`）的配置文件里，用 `uv run ruclogin credentials` 修改。

## 运行方式

- **轮次**：名额在教务系统时钟的每个五分钟整点放出，所以只在整点前 3 秒到整点后 7 秒之间发请求，默认每秒 6 个，最多 10 个，各门课平均分配。两轮之间只检查一次登录。
- **启动前检查**：`run` 每次启动都会检查，有致命问题（没有登录、登录失效、课程列表为空或不完整、混有多个学期、学期不在选课期）就拒绝启动。确定是检查本身出错时，可加 `--force`。
- **登录失效**：教务系统的登录不到两小时就会过期。一旦请求被告知未登录，程序停下这一轮，自动重新登录（包括识别验证码）。重新登录不成功时，运行会停止、响铃并发通知。
- **夜间关闭**：有些晚上教务系统 23:00 前后到 06:00 对所有请求都回复 404。程序发现后暂停轮次，每 15 分钟探测一次，恢复后继续。
- **定时运行**：`--from` 和 `--until` 接受 `HH:MM` 或 `YYYY-MM-DD HH:MM`，按本机时钟。

```bash
uv run rucourse run --yes --until 08:00
uv run rucourse run --yes --from 09:00 --until 12:00   # 九点开放选课，08:59:57 发出第一批请求
```

## 设置

设置保存在 `config.toml`（位置见 `rucourse paths`），每一项都可以用 `RUCOURSE_*` 环境变量覆盖。

| 键 | 默认 | 含义 |
| --- | --- | --- |
| `requests_per_second` | `6` | 每秒请求数，最多 10。 |
| `round_interval_minutes` | `5` | 轮次间隔（分钟），至少 2，且要能整除 60。 |
| `silent` | `false` | 设为 `true` 关闭选上课时的提示音。 |
| `notify_url` | 关 | 推送到手机。网址里有 `{text}` 时把消息填进去后 GET（Bark、Server酱）；没有时把消息作为 POST 正文（ntfy、webhook）。设为 `off` 关闭。 |
| `notify_email` | 关 | 把同样的消息发到这个邮箱，需要同时设置下面三个 `smtp_*`。 |
| `smtp_host` | | SMTP 服务器，如 `smtp.qq.com`、`smtp.163.com`。 |
| `smtp_port` | `465` | `465` 用 SSL，`587` 用 STARTTLS。 |
| `smtp_user` | | 发件账号，通常就是收件地址。 |
| `smtp_password` | | QQ 邮箱和 163 填 SMTP 授权码，不是登录密码。 |

通知最多三类：选上课、登录失效且无法重新登录、结束汇总。只含课程名、时间和数量，不含 cookie、token 或请求内容。推送失败只记一条警告，不会让运行停下。

```bash
uv run rucourse config set notify_url "https://api.day.app/你的KEY/{text}"   # Bark
uv run rucourse config set notify_email you@qq.com
uv run rucourse config set smtp_host smtp.qq.com
uv run rucourse config set smtp_user you@qq.com
uv run rucourse config set smtp_password 你的授权码
```

## 隐私

所有数据只留在本机。只会连接 `v.ruc.edu.cn`、`jw.ruc.edu.cn` 和你自己设置的通知地址。保存的请求头经过白名单过滤，日志里不写 cookie 和 token。状态目录、cookie 和配置文件都只有本人可读写。

## 开发

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
```
