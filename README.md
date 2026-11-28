# Bing Rewards Automation

全自动化的 Microsoft Rewards (Bing Rewards) 积分任务执行脚本。基于 [DrissionPage](https://github.com/g1879/DrissionPage) 驱动，支持有界面（GUI）与无头（Headless）双模式自适应，支持多账号轮询与本地 Cookie 持久化。

## ✨ 特性

- 🚀 **智能浏览器驱动**：基于 DrissionPage，免 webdriver，支持 Chrome 与 Edge。
- 🛡️ **账号会话隔离**：每个账号使用独立的 `browser_profiles/<账号哈希>/`，保留 Cookie 与浏览器会话数据。
- 🔄 **自动自愈降级**：优先以桌面窗口模式运行，若处于 Windows Server、锁屏或计划任务（ZTasker）无交互式桌面环境，自动平滑切换至 Headless 无头模式。
- 👥 **多账号与本地凭证**：
  - 支持多账号轮询切换；
  - 优先复用账号的浏览器会话，完整保存各登录域的 Cookie，过期后再尝试密码登录；
  - 自动拒绝 Passkey / Windows Hello 弹窗中断。
- 🔍 **全方位任务覆盖**：
  - PC 端 / 移动端桌面端搜索点数；
  - 每日热点资讯热搜词动态拉取（内置多重公共 API 与本地兜底词库）；
  - 必应视觉搜索（Visual Search）图片上传任务；
  - 新闻阅读与日常任务打卡。
- 🛠️ **配套诊断工具**：内置 `diag.py`，秒级排查浏览器路径、端口连通性及 CDP 接口状态。

---

## 📦 快速开始

### 1. 安装依赖

推荐 Python 3.9 ~ 3.13 环境：

```bash
pip install -r requirements.txt
```

### 2. 配置账号

复制配置模板：
```bash
cp bing_accounts.example.json bing_accounts.json
```

编辑 `bing_accounts.json`，填入你的微软账号与密码：
```json
[
  {
    "username": "your_account@outlook.com",
    "password": "your_password"
  }
]
```

> **注意**：`bing_accounts.json` 和生成的 `bing_cookies.json` 已被加入 `.gitignore`，不会被上传。

### 3. 可选：配置代理（可选环境变量）

若需使用品赞等第三方代理，可在系统环境中设置：
```bash
export PINZAN_API_URL="你的品赞提取链接"
```

---

## 🚀 运行方式

### 运行完整自动化任务
```bash
python run.py
```

### 指定无头模式运行（适合云服务器 / 后台挂机）
```bash
python run.py --headless
```

### 调试单个账号登录
```bash
# 调试账号 1（使用本地 Cookie 优先）
python -m bing_rewards.debug_login 1

# 调试账号 1（强制纯密码重新登录并刷新 Cookie）
python -m bing_rewards.debug_login 1 --no-cookie
```

### 云电脑首次验证及登录状态保存

在有桌面的云电脑中运行以下命令。程序先恢复已有会话或 Cookie，再自动填写配置中的账号密码。自动登录成功后保存会话并退出。如果遇到验证码、批准或密码错误，会保留当前页面并最多等待 5 分钟，供你完成验证后保存会话。

```bash
python -m bing_rewards.debug_login 1 --manual
```

后续用 `python run.py` 或 `python run.py --headless` 运行任务。已有 `python bing.py` 计划任务也会转到同一套实现。

更新项目时保留本机的 `browser_profiles/` 和 `bing_cookies.json`，并让计划任务使用相同的系统用户与项目目录。账号缓存兼容原来的 JSON 格式，新写入的 Cookie 包含域、路径、有效期及安全属性。

微软要求验证码或批准时，仍需完成相应验证。本地配置中的密码必须有效，才能在会话失效后使用密码重新登录。

### 浏览器底层启动诊断
遇到启动失败或环境异常时，运行以下命令秒级排查：
```bash
python diag.py
```

---

## ⚠️ 免责声明

本项目仅供 Python 自动化技术交流与学习使用，请勿用于非法用途或恶意刷取积分。

