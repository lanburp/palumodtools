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
- 🎨 **暗色主题**：护眼配色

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
- 模块化设计：PathDetector / ModManager / ModLibrary / NotesManager / Settings / Theme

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
