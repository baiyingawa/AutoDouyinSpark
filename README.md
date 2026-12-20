# AutoDouyinSpark v3.1.10

抖音自动续火花助手 — Electron 桌面端。  
通过 Playwright + Cookie 登录，每天自动向好友发送续火花消息，支持 Web 可视化控制面板。

🌐 **官网**: [https://douyin.uuovo.xyz/](https://douyin.uuovo.xyz/)
🌐 **加速下载**: [https://douyin.uuovo.xyz/api/download-latest.html](https://douyin.uuovo.xyz/api/download-latest.html)

## 截图

![主页仪表盘](docs/screenshots/dashboard.png)
![好友管理](docs/screenshots/friends.png)
![设置界面](docs/screenshots/settings.png)

## 功能

- **自动续火花** — 每天凌晨/傍晚自动向指定好友发送消息
- **Web 控制面板** — Electron 桌面应用，可视化操作
- **好友管理** — 添加/删除目标好友
- **发送历史** — 火花天数趋势折线图、截图回放
- **Cookie 管理** — 扫码登录 / 导入 Cookie，检测有效期
- **邮件提醒** — Cookie 过期前自动发邮件通知
- **调度器** — 内置定时任务，支持限制发送时间配置
- **数据中心** — 多好友趋势筛选、头像节点与发送记录展示
- **好友卡片** — 支持竖向卡片、拖动排序、编辑与更新
- **历史保护** — 续火历史原子写入，并每三天自动备份
- **多账户** — 登录页可新增/切换账户，各账户的 Cookie、好友、历史、截图和火花状态完全隔离
- **无头模式** — 可选择隐藏浏览器后台运行
- **状态页** — 查看应用调度器与 Windows 计划任务状态
- **并发续火** — 最多 8 个好友并行处理，并使用跨进程锁防止重复发送
- **私聊保护** — 自动识别带人数括号的群聊并跳过，避免误发到群聊
- **抖音号识别** — 从聊天头像打开的个人页读取抖音号

## 下载安装

> 💡 如果你只想直接使用，**不需要自己编译**，请从 GitHub Releases 下载安装包：

[⬇️ 加速下载](https://douyin.uuovo.xyz/api/download-latest.html) | [GitHub Releases](https://github.com/baiyingawa/AutoDouyinSpark/releases)

- 下载后双击安装，按提示完成安装
- 安装后桌面会生成「AutoDouyinSpark」快捷方式
- 首次启动请扫码登录抖音账号

---

## 快速开始

以下方式适用于开发/调试：

```bash
# 1. 安装依赖
cd electron-app
npm install

# 2. 确保 Playwright 已安装
pip install playwright
playwright install chromium

# 3. 启动
npm run dev
```

## 使用说明

### 首次使用

1. 启动后进入登录页 → 扫码登录抖音
2. 登录成功后 Cookie 自动保存
3. 进入好友页 → 添加需要续火花的好友

### 续火花

- 主页点击「立即发送」手动触发
- 或等待调度器在限制发送时间（自定义，可选择关闭）自动执行
- 每次发送后自动截图存档

### Cookie 过期

- Cookie 约 1~2 月过期
- 过期后主页会显示「Cookie 无效」，点击「重新登录」扫码
- 或通过「导入 Cookie」粘贴 Cookie-Editor 导出的 JSON

## 技术栈

| 层 | 技术 |
|---|------|
| 前端 | React 18 + TypeScript + Tailwind CSS + Lucide |
| 桌面壳 | Electron 33 |
| 构建 | Vite 6 + vite-plugin-electron |
| 自动化 | Python 3.10 + Playwright |
| 图表 | Chart.js (react-chartjs-2) |

## 项目结构

```
AutoDouyinSpark/
├── douyin_spark.py              # Python 火花发送核心
├── email_alert.py               # Cookie 过期邮件提醒
├── electron-app/                # Electron 桌面应用
│   ├── src/
│   │   ├── main/                # 主进程（IPC、调度器）
│   │   ├── renderer/            # 渲染进程（React UI）
│   │   └── preload/             # 预加载桥接
│   └── python/                  # Python 引擎
│       ├── engine.py            # CLI 统一入口
│       ├── login_helper.py      # 扫码登录
│       └── email_alert.py       # 邮件提醒
├── spark_config.json            # 用户配置
└── screenshots/                 # 发送截图存档
```

## 配置

### spark_config.json

```json
{
  "target_users": ["好友A", "好友B"],
  "message_template": "[Auto]火花火花！{time}",
  "timeWindowsEnabled": true,
  "timeWindows": [
    { "start": 1, "end": 7 },
    { "start": 17, "end": 19 }
  ],
  "autoStart": false,
  "hideBrowser": true
}
```

## 版本历史

| 日期 | 版本 | 说明 |
|------|------|------|
| 2026-09-13 | v3.1.9 | 修复刷新天数、误跳登录和多好友续火确认逻辑 |
| 2026-12-20 | v3.1.10 | 优化首页，修复刷新天数、登录误跳和重复发送 |
| 2026-09-13 | v3.1.8 | 修复火花天数识别覆盖不完整会话、历史重复写入旧缓存的问题 |
| 2026-09-10 | v3.1.7 | 修复数据页“在图表中显示头像”：勾选后在每位好友最新数据点显示头像，同天数数据点自动错位堆叠 |
| 2026-09-06 | v3.1.6 | 修复聊天页加载后弹窗导致发送失败、好友搜索匹配失败及立即发送结果显示错误的问题 |
| 2026-09-06 | v3.1.5 | 修复并发发送结果未正确回传，避免实际发送成功却显示失败 |
| 2026-09-06 | v3.1.4 | 修复手动导入 Cookie 后无法完成登录校验并返回首页的问题 |
| 2026-09-06 | v3.1.3 | 修复 Windows 计划任务 XML 编码和用户 SID 配置问题 |
| 2026-09-06 | v3.1.2 | 修复网页登录脏数据、异常 Cookie 类型和主页切换误跳登录问题 |
| 2026-09-05 | v3.1.1 | 增加浏览器内存压力保护，发生 OOM 时自动降低并发数 |
| 2026-09-04 | v3.1.0 | 新增多账户管理、账户备注/暂停/导出/删除及账户数据隔离 |
| 2026-09-04 | v3.0.0 | 全局界面重构；好友卡片管理；数据页多好友图表、头像节点和历史备份 |
| 2026-09-04 | v2.9.1 | 修复 Cookie 检查竞态，避免登录状态被旧结果覆盖 |
| 2026-09-03 | v2.9.0 | 修复首页状态卡片与火花天数联动、强制发送目标失效、历史记录丢失；新增最多 8 路好友识别并发、版本号显示和设置页顺序优化 |
| 2026-09-03 | v2.8.0 | 修复登录后首页跳转、私聊/群聊定位、重复启动与截图保存；新增状态页、8线程并发续火和个人页抖音号识别 |
| 2026-08-14 | v2.7 | 好友三级匹配（备注名/抖音号/头像）、首次添加自动识别抖音号与头像、好友改名功能 |
| 2026-06-20 | v2.3 | 自启动策略重构（HKCU\Run）、首次登录弹窗确认、统一数据目录 |
| 2026-06-19 | v2.1 | 头像抓取、强制发送、系统托盘、自动更新、应用图标 |
| 2026-06-18 | v2.0 | Electron 桌面端重构，Web 控制面板、好友管理、历史图表、扫码登录、调度器 |
| 2026-05-28 | v0.2 | 新增 Cookie 过期邮件提醒、Flask Web 控制面板 |
| 2026-05-27 | v0.1 | 初版 CLI 脚本，自动发消息 |
