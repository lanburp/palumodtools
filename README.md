# 幻兽帕鲁 Mod 管理器 (Palworld Mod Manager)

基于 Python tkinter 的多目录 Mod 管理工具，支持 `.pak`、UE4SS 和 PalSchema 三类 Mod。

## 功能

- 📦 **三步管理**：~mods (.pak)、UE4SS Mods、PalSchema 独立标签页
- 🔍 **自动检测**：自动扫描 Steam/注册表定位游戏路径
- 📚 **Mod 仓库**：本地仓库，按类型分三级目录（paks / ue4ss / palschema）
- ↔️ **智能安装**：安装时自动检测 Mod 类型并确认目标目录
- 📝 **备注系统**：支持长文本备注，游戏 ↔ 仓库双向自动同步
- 🕐 **更新时间**：日期选择器手动设置，两侧同步
- ✅ **安装状态**：仓库中标记已安装/未安装
- ⬇️ **应用内下载（Nexus Mods）**：新增「下载(Nexus)」标签页，搜索 / 浏览 / 一键下载，全程在应用内完成，无需跳转浏览器
- 🎨 **暗色主题**：护眼配色

## 使用 Nexus Mods 下载

1. 在 Nexus Mods 网站（nexusmods.com）登录后，进入 账户 → API Access，生成免费的 Personal API Key。
2. 在管理器「下载(Nexus)」标签页右上角点击「🔑 设置/修改 Key」，粘贴 API Key（仅在本地保存，不会上传）。
3. 输入关键词搜索（或留空浏览全部），选择 Mod → 选择文件 → 点击「⬇️ 下载所选文件」。
4. 下载完成后自动识别类型并加入 Mod 仓库，可一键安装到游戏。

> 说明：Nexus Mods 的 API 有 1 次/秒的限流，下载大文件时进度条会实时显示。部分文件可能需要 Nexus 会员才能下载。

## 使用方式

### 源码运行
```bash
python palworld_mod_manager.py
```

### 打包为 exe
```bash
pip install pyinstaller
pyinstaller --onefile --windowed --name PalworldModManager palworld_mod_manager.py
```

## 技术栈

- Python 3.13 + tkinter（纯标准库，无第三方依赖）
- PyInstaller 单文件打包
- 模块化设计：PathDetector / ModManager / ModLibrary / NotesManager / Settings / Theme / NexusAPI / DownloadTabPanel

## 目录结构

```
幻兽帕鲁mod管理器/
├── palworld_mod_manager.py   # 主程序源码
├── mod_library/              # 本地 Mod 仓库
│   ├── paks/                 # .pak 格式 Mod
│   ├── ue4ss/                # UE4SS Lua Mod
│   └── palschema/            # PalSchema 配置 Mod
└── README.md
```
