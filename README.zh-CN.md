# 中国人民大学选课工具

[English](README.md) · **中文**

> ⚠️ **警告**：本工具仅供学习与参考。教务处已对使用自动化选课脚本的同学作出过处罚
> （包括要求写检讨）。**如果你不理解这个程序在做什么、不能自行判断风险，请不要使用。**
> 使用本工具的一切风险由使用者自行承担；对因使用或依赖本工具造成的任何直接或间接损失，
> 作者不承担责任。

这是一个 `uv` 工作区，包含两个包。它是对
[panjd123/RUC-CourseSelectionTool](https://github.com/panjd123/RUC-CourseSelectionTool)
的重写，维护于 [github.com/wianger/rucource](https://github.com/wianger/rucource)。

- **`ruclogin`** —— 用 Playwright 打开真实的统一登录页面，保存登录后的会话。
- **`ruccourse`** —— 用保存的会话，通过异步 HTTP 重放抓取到的选课请求。

## 安装 uv

开发和测试都在 Linux 上。代码里有 macOS 和 Windows 的分支，`uv` 也能装，
但没有在那两个平台上跑过，请当作未经测试。

下面的一切都由 [uv](https://docs.astral.sh/uv/) 驱动：它负责 Python 解释器、虚拟环境和锁文件。装一次即可：

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (PowerShell)
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

也可以通过 Homebrew（`brew install uv`）、Scoop（`scoop install uv`）、WinGet
（`winget install --id=astral-sh.uv -e`）或 pipx（`pipx install uv`）安装。装完后重开终端，
确认 `uv` 在 `PATH` 里：

```bash
uv --version
```

**不需要**自己安装 Python。本项目要求 Python 3.12 或更新；系统里没有的话，`uv sync` 会自动下载一个。

## 快速开始

```bash
git clone https://github.com/wianger/rucource.git
cd rucource

uv sync --all-packages
uv run playwright install chromium

uv run ruccourse setup            # 登录、在浏览器里把想选的课各点一次、检查配置
uv run ruccourse run --simulate   # 几秒钟内排练一整晚
uv run ruccourse run
```

`setup` 就是 `login` → `collect` → `doctor` 一口气跑完，哪一步失败就停在哪一步。三者也各自是独立命令。

`--simulate` 是第一个该试的命令，也是唯一一个在什么都还没成功之前就能跑的命令：它在几秒钟内对着一个
假教务系统跑完一整晚的轮次；有了你自己的课程列表和设置就用你的，没有就用一对演示课程。**它不会发出任何请求。**

## 命令

```bash
uv run ruccourse setup      # 首次运行：login、collect、doctor
uv run ruccourse login      # 登录；第一次会问学号密码
uv run ruccourse collect    # 在浏览器里抓取选课请求；追加到已有列表
uv run ruccourse courses    # 查看 / 调序 / 删除已抓取的课程
uv run ruccourse doctor     # 离线：配置还缺什么
uv run ruccourse check      # 在线：保存的会话还有效吗
uv run ruccourse run        # 选课主循环（-y 跳过确认）
uv run ruccourse run --simulate   # 对着假系统排练一晚
uv run ruccourse paths
uv run ruccourse config list

uv run ruclogin credentials # 修改学号密码，或不登录只保存它们
uv run ruclogin check       # 校验保存的会话（只读）
uv run ruclogin reset       # 删除会话状态和凭据
```

`ruclogin` 有自己的命令行（`ruclogin login`、`check`、`paths` 等），供单独安装它的人使用；
`ruccourse login` 是同一个登录流程，只是指向 `ruccourse` 自己的状态目录。

### 之后再加一门课

`collect` 是往已有列表里追加：只点新的那门课，它会排在原有课程之后。点到已在列表里的课会提示"已抓取"，
不会重复记录。若抓到的是另一个学期的课，旧列表就是上学期的，会被整个替换；`collect --replace` 则是主动从头开始。

### 登录

`ruccourse login`（或 `ruclogin login`）会自己尝试登录：在无头浏览器里用 `ddddocr` 识别验证码并提交表单——不到必要时不会弹出窗口。
第一次运行时它会问你的学号和密码，因为没有这些就没法提交——在任一提示处直接回车即可跳过，改为在浏览器里手动登录。

密码存进系统钥匙串。只有传了 `--allow-plaintext-password`，它才会被写进配置文件。

`ruclogin credentials` 可以之后修改，或者不登录只保存。这两个命令都要求真实终端，密码是敲进去的而不是传来传去；
在做不到的地方——脚本、容器——它们改读环境变量 `RUCLOGIN_USERNAME` 和 `RUCLOGIN_PASSWORD`。

自动登录走不通时——验证码认不出、二次验证、页面出于验证码以外的原因拒绝——才会打开一个浏览器窗口让你接着完成。运行中途没有人在，就不开窗口：自动尝试就是全部。

它最多提交**三次**猜测。识别验证码和换一张都是免费的，所以识别失败就直接丢掉、不提交；只有提交才算在账号头上，
而且只在页面明确说是验证码错了的时候才重试。错误的密码绝不会提交第二次。见 ADR-0004。

### 起飞前检查

`doctor`、`check` 和 `run` 的开头问的是同一个问题：这套配置值得花一晚上吗？`doctor` 只看文件，
`check` 和 `run` 还会问服务器。

`run` 每次都做这项检查，答案是否就**拒绝启动**——因为这里要紧的故障，正是那些不到早上你根本不会发现的。
致命项：没有保存的会话、服务器不认的会话、空课程列表、缺少请求所需字段的课程、混了学期的列表、
学期已不在选课期的列表。仅提示、可以跨过去的：没抓到请求头、没装 Playwright、
日志目录不可写、速率接近上限。

`--force` 强行启动。它是留给"检查本身出错"的情况的——最可能是学期日历不对。

两个 `check` 都是只读的：没有保存的会话时直说并以非零退出，而不是打开浏览器。它们区分"服务器说不行"
和"服务器没回答"，所以一次网络抖动不会把你打发去重新登录。

### 排练一晚

```bash
uv run ruccourse run --simulate            # 三轮
uv run ruccourse run --simulate --until 23:59   # 到指定时间为止
```

模拟的教务系统故意不友好：它的时钟和你的差一秒左右，回复慢吞吞，二十个请求里拒一个，五十个里丢一个。
下一轮的整点时刻会放出一个名额，你可以看着高峰把它抢下来。什么都不会发出去，而且排练用的是一个一次性的状态目录——
它绝不会写你的 `courses.json`。

这是排练，不是预报。真实系统更慢、更难预测，而且会记下你发的每一个请求。

### 轮次

请求不是连续发出的。发送窗口在每个整点时刻前 `round_lead_seconds` 秒打开，持续 `round_window_seconds` 秒——
默认每 5 分钟里开 31 秒。两轮之间，会话在上一轮刚结束时检查一次；连接池在窗口打开前一点点预热好，
这样一轮的头几个请求不用付 TLS 握手的代价。窗口按服务器的时钟对齐，时钟从响应的 `Date` 头里读。

### 高峰

名额是**在**五分钟整点放出的，所以窗口内不是均匀发送。以整点为中心的 `peak_seconds` 秒内——从整点前 2 秒开始——
请求以 `peak_requests_per_second` 的速率发出，并发数按需放开；窗口的其余部分（"肩部"）仍按 `requests_per_second` 发送。
默认设置下，能抢到名额的那六秒里有 60 个请求，其余 25 秒里约 50 个；而原来，最要紧的那一秒里只有两个。
连接池按高峰的规模预热，因为在高峰**当中**新开连接，握手的代价恰好落在最要紧的那一刻。

### 会话失效

教务系统的会话不到两小时就会过期。程序从轮次本身得知这件事：一个选课请求被答以 HTTP 401、或被重定向回登录页，
就是证据；程序在第一个这样的回复上停下这一轮，当场重新登录——自动完成、含验证码、不需要有人在键盘前。
两轮之间只检查一次，在等待开始、余裕最多的时候；要是连登录都来不及塞进窗口之前，就干脆不检查。
自己登不回去的运行会停下、响铃，并提示运行 `ruccourse login`。见 ADR-0005。

### 闭馆

有些晚上 23:00 前后，教务系统开始对所有请求回 HTTP 404，一直到 06:00。一整轮全是"not found"会让运行进入**闭馆**状态：
不再发轮次，每十五分钟探测一次以防今晚关得比平时短，到 `reopens_at`（默认 `06:00`，按服务器时钟）或第一次探测有回应时恢复轮次——
以先到者为准。`--until` 照样按时结束运行。到早上会话早就死了；第一次检查或第一个回复会发现这一点并重新登录。

### 志愿顺序

课程按 `ruccourse courses list` 显示的顺序尝试，最上面的最优先。用 `ruccourse courses move 2 1` 调序。
这不只是口味问题：同类课程的名额上限是共享的，抢到靠后的志愿可能花掉最想要的那门课所需的额度。
把 `preference_weight` 设到 1 以下，可以把更多请求投向列表靠前的课程。

### 无人值守运行

```bash
uv run ruccourse run --yes --until 08:00
uv run ruccourse run --yes --from 09:00 --until 12:00   # 九点开放选课
```

`--from` 让运行先等着，直到第一轮可以瞄准该时刻之后的第一个五分钟整点——发送窗口仍照常提前打开，
所以 `--from 09:00` 的第一批请求在 08:59:45 发出。起飞前检查在启动时就做，会话失效在早饭时就能发现，
不用等到九点；状态栏会倒计时到开始。两个参数都接受 `HH:MM`（今天或明天最近的那个）或 `YYYY-MM-DD HH:MM`，按本机时钟。

## 配置

设置存放在 `ruccourse paths` 报告的 `config.toml` 里，每一项都可以用 `RUCCOURSE_*` 环境变量覆盖。

```bash
uv run ruccourse config list
uv run ruccourse config set requests_per_second 3
```

每一项的含义和默认值见[英文 README 的配置表](README.md#configuration)。最常改的几项：

| 键 | 默认 | 含义 |
| --- | --- | --- |
| `requests_per_second` | `2.0` | 肩部的目标发送速率。不得超过硬上限（每秒 10 次；硬上限不是配置项，改不了）。 |
| `peak_seconds` / `peak_requests_per_second` | `6` / `10.0` | 高峰的长度与速率。`peak_seconds = 0` 关闭高峰。 |
| `preference_weight` | `1.0` | 小于 1 时把更多请求投向列表靠前的课程；`0.5` 让第一志愿拿到第二志愿两倍的份额。 |
| `round_interval_minutes` | `5` | 轮次间隔（分钟）。必须 `>= 2` 且整除 60。 |
| `reopens_at` | `06:00` | 一晚 404 之后教务系统恢复的时刻（服务器时钟）。 |
| `silent` | `false` | 设为 `true` 关闭选到课时的提示音。 |
| `notify_url` | *(关)* | 把提示音的内容推到手机上：选到课、会话失效且无法重新登录、结束摘要。URL 里有 `{text}` 就把消息放进去后 GET（Bark、Server酱）；没有就把消息作为 POST 正文（ntfy、任意 webhook）。设为 `off` 清除。 |
| `notify_email` | *(关)* | 同样三条消息改发邮件，发到这个地址。需要下面三个 `smtp_*`；`doctor` 会说还缺哪个。 |
| `smtp_host` | | 邮箱的 SMTP 服务器，如 `smtp.qq.com`、`smtp.163.com`。 |
| `smtp_port` | `465` | `465` 是 SSL，`587` 是 STARTTLS，按邮箱说明填。 |
| `smtp_user` | | 发件账号，通常就是 `notify_email` 那个地址。 |
| `smtp_password` | | QQ 邮箱和 163 填的是邮箱设置里的 SMTP **授权码**，不是登录密码。`config` 里显示为掩码。 |

`ruclogin` 有自己的 `config.toml`，包含 `username`、`browser`（`chromium` / `chrome` / `msedge`）、`headless` 和超时。
密码存在系统钥匙串里，绝不进配置文件——除非你明确传了 `--allow-plaintext-password`。

### 推送通知

提示音只能传到笔记本所在的房间。`notify_url` 能传到手机：

```bash
uv run ruccourse config set notify_url "https://api.day.app/你的KEY/{text}"          # Bark
uv run ruccourse config set notify_url "https://sctapi.ftqq.com/你的KEY.send?title=ruccourse&desp={text}"  # Server酱 → 微信
uv run ruccourse config set notify_url "https://ntfy.sh/你的主题"                     # ntfy 或任意 webhook
```

也可以发邮件，手机上什么都不用装。用同一个邮箱发给自己就行；QQ 邮箱和 163 填的是邮箱设置里开启 SMTP 后给的授权码，
不是登录密码：

```bash
uv run ruccourse config set notify_email you@qq.com
uv run ruccourse config set smtp_host smtp.qq.com      # smtp.163.com、smtp.ruc.edu.cn……
uv run ruccourse config set smtp_user you@qq.com
uv run ruccourse config set smtp_password 你的授权码
```

两条路任选，也可以都开。一晚最多三条——`Won 经济学原理I07班`、运行放弃的原因（会话无法续期）、结束摘要——此外没有别的：
不含 payload、cookie、token，只有课程名、时间和计数。推送失败只在日志里记一条警告，绝不会让运行停下。
`doctor` 只显示发到哪个主机、哪个地址，不显示 key 和密码。排练不推送。

## 隐私

一切都留在你的机器上。没有遥测、没有使用统计、没有远程开关——唯一联系的主机是 `v.ruc.edu.cn`、`jw.ruc.edu.cn`，
以及你自己填进 `notify_url` 的那一个。
抓取的请求头经过白名单过滤，cookie 和 token 绝不会写进日志。

保存的会话等于你教务账号的完整访问权，所以状态目录、cookie 缓存和配置文件都以仅本人可读写（`0600`）的方式写入。
密码进系统钥匙串，不会以明文落盘——除非你自己传了 `--allow-plaintext-password`。

## 看着它跑

`ruccourse run` 显示一张实时表格——每门课一行，含请求数、无效比例和当前状态——外加一行表头：发送速率、总数，
以及两轮之间到下一轮的倒计时。警告和"Selected X"在表格上方滚动，不打扰表格。

想看原始日志流就传 `--verbose`（或 `--debug`）；输出不是终端时表格会自动省略，所以重定向到文件或在 cron 下运行都很干净。
无论如何，一切都会进日志文件。

`ruccourse run` 退出时打印总结——抢到了什么、没抢到什么、多少请求、多长时间——用 Ctrl+C 停掉时也一样。日志在 5 MB 时轮转。

### 轮次记录

每次运行还会留下一份**轮次记录**：`ruccourse paths` 里 `records` 目录下的一个 JSONL 文件，以运行开始的时刻命名。
每一轮一行——发出多少请求、回复是什么、延迟分布、服务器时钟偏差、高峰时的并发数——以及每一个回复内容不是"没有名额"的请求一行，
标出它落在所瞄准的整点之后第几秒。总结会引用它：

```
Won 经济学原理I07班 at +3.2s from the 13:00 mark (Round 14 of 27, 71 requests, offset -1.4s)
```

名额在整点放出，所以一个回复落在一轮中的哪一秒，是唯一值得据以调参的数字。记录里不含任何请求体、cookie 或 token；
记录永久保留（一晚只有几 KB）。

`--simulate` 写的是同样的文件，但放在 `records/rehearsals` 下，不和真实记录混在一起。
`ruccourse tune` 只在一条真实轮次都没有时才读排练记录，并在开头说明——这样 `run --simulate` 再 `tune`
这一整套流程在花掉一个晚上之前就能试，排练也永远不会被当成教务系统的证据。

## 运行时路径

运行时文件放在各平台标准的用户目录下：

```bash
uv run ruccourse paths
uv run ruclogin paths
```

也可以改用一个自包含的目录，测试时很方便：

```bash
uv run ruccourse run --config-dir ./local-state
```

## 开发

```bash
uv sync --all-packages --dev
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
uv build packages/ruclogin
uv build packages/ruccourse
```
