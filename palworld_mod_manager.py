#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
幻兽帕鲁 (Palworld) Mod 管理器 v3
基于 tkinter 的多目录 Mod 管理工具
支持三个 Mod 目录：~mods / UE4SS Mods / PalSchema
Mod 站点：Nexus Mods
"""

from __future__ import annotations

import os
import sys
import json
import shutil
import zipfile
import threading
import webbrowser
import re
import time
import datetime
import urllib.request
import urllib.parse
import urllib.error
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

IS_WINDOWS = sys.platform == "win32"


def get_app_dir() -> str:
    """获取应用所在目录（兼容 PyInstaller 打包和直接运行）"""
    if getattr(sys, 'frozen', False):
        # PyInstaller 打包后
        return os.path.dirname(os.path.abspath(sys.executable))
    else:
        return os.path.dirname(os.path.abspath(__file__))

# ═══════════════════════════════════════════════════════════
# 路径检测
# ═══════════════════════════════════════════════════════════
class PathDetector:
    """检测 Palworld 安装路径及三个 Mod 子目录"""

    STEAM_COMMON = "steamapps/common/Palworld"

    MOD_DIR_SPECS = [
        {"key": "paks_mods",  "label": "~mods (.pak)",  "subpath": "Pal/Content/Paks/~mods",
         "hint": "存放 .pak 格式 Mod",
         "fallback_subpaths": []},
        {"key": "ue4ss_mods", "label": "UE4SS Mods",    "subpath": "Pal/Binaries/Win64/ue4ss/Mods",
         "hint": "存放 Lua / 蓝图 Mod（文件夹）",
         "fallback_subpaths": ["Mods/NativeMods/UE4SS/Mods"]},
        {"key": "palschema",  "label": "PalSchema",     "subpath": "Pal/Binaries/Win64/ue4ss/Mods/PalSchema/mods",
         "hint": "存放 PalSchema 配置 Mod",
         "fallback_subpaths": ["Mods/NativeMods/UE4SS/Mods/PalSchema/mods"]},
    ]

    # UE4SS 自带系统文件，默认隐藏
    UE4SS_SYSTEM_ITEMS = {
        "BPML_GenericFunctions",
        "BPModLoaderMod",
        "CheatManagerEnablerMod",
        "ConsoleCommandsMod",
        "ConsoleEnablerMod",
        "Keybinds",
        "LineTraceMod",
        "mods.json",
        "mods.txt",
        "shared",
    }

    @classmethod
    def detect_game_root(cls) -> str | None:
        if IS_WINDOWS:
            root = cls._scan_registry()
            if root:
                return root
            return cls._scan_steam()
        return None

    @classmethod
    def detect_all_mod_dirs(cls, game_root: str) -> list[dict]:
        results = []
        for spec in cls.MOD_DIR_SPECS:
            # 先试主路径，再试 fallback
            found_path = ""
            for candidate in [spec["subpath"]] + spec.get("fallback_subpaths", []):
                full = os.path.join(game_root, candidate)
                if os.path.isdir(full):
                    found_path = os.path.normpath(full)
                    break
            results.append({
                "key": spec["key"],
                "label": spec["label"],
                "path": found_path,
                "hint": spec["hint"],
                "exists": bool(found_path),
            })
        return results

    @classmethod
    def _scan_registry(cls) -> str | None:
        try:
            import winreg
            uninstall_keys = [
                (winreg.HKEY_LOCAL_MACHINE,
                 r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_LOCAL_MACHINE,
                 r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                (winreg.HKEY_CURRENT_USER,
                 r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            ]
            for hkey, subkey in uninstall_keys:
                try:
                    with winreg.OpenKey(hkey, subkey) as key:
                        for i in range(winreg.QueryInfoKey(key)[0]):
                            try:
                                sub_name = winreg.EnumKey(key, i)
                                with winreg.OpenKey(key, sub_name) as app_key:
                                    try:
                                        name, _ = winreg.QueryValueEx(app_key, "DisplayName")
                                        if "palworld" in name.lower() or "幻兽帕鲁" in name:
                                            loc, _ = winreg.QueryValueEx(app_key, "InstallLocation")
                                            if os.path.isdir(loc):
                                                return os.path.normpath(loc)
                                    except (FileNotFoundError, OSError):
                                        continue
                            except OSError:
                                continue
                except OSError:
                    continue
        except ImportError:
            pass
        return None

    @classmethod
    def _scan_steam(cls) -> str | None:
        steam_root = None
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                              r"SOFTWARE\WOW6432Node\Valve\Steam") as key:
                steam_root, _ = winreg.QueryValueEx(key, "InstallPath")
        except (OSError, ImportError):
            pass

        candidates = [
            r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam",
            r"D:\Steam", r"E:\Steam",
        ]
        if not steam_root or not os.path.isdir(steam_root):
            for c in candidates:
                if os.path.isdir(c):
                    steam_root = c
                    break
        if not steam_root:
            return None

        lib_paths = []
        vdf = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
        if os.path.isfile(vdf):
            try:
                with open(vdf, "r", encoding="utf-8") as f:
                    content = f.read()
                lib_paths.extend(re.findall(r'"path"\s+"([^"]+)"', content))
            except Exception:
                pass
        lib_paths.append(steam_root)

        for lib in lib_paths:
            pal_root = os.path.join(lib, cls.STEAM_COMMON)
            if os.path.isdir(pal_root):
                return os.path.normpath(pal_root)
        return None


# ═══════════════════════════════════════════════════════════
# Mod 仓库（本地存储已下载的 Mod）
# ═══════════════════════════════════════════════════════════
class ModLibrary:
    """管理本地 Mod 文件库（按类型分三级目录）"""

    TYPE_DIRS = {
        "paks_mods": "paks",
        "ue4ss_mods": "ue4ss",
        "palschema": "palschema",
    }

    @classmethod
    def _base_dir(cls) -> str:
        d = os.path.join(get_app_dir(), "mod_library")
        os.makedirs(d, exist_ok=True)
        return d

    @classmethod
    def _type_dir(cls, lib_key: str) -> str:
        """获取某类型的子目录"""
        d = os.path.join(cls._base_dir(), cls.TYPE_DIRS[lib_key])
        os.makedirs(d, exist_ok=True)
        return d

    @classmethod
    def list(cls) -> list[dict]:
        """列出仓库中所有 Mod 条目（遍历三个子目录）"""
        items = []
        for lib_key, dirname in cls.TYPE_DIRS.items():
            subdir = os.path.join(cls._base_dir(), dirname)
            if not os.path.isdir(subdir):
                continue
            for name in os.listdir(subdir):
                fp = os.path.join(subdir, name)
                is_dir = os.path.isdir(fp)
                if not (is_dir or os.path.isfile(fp)):
                    continue
                size = os.path.getsize(fp) if not is_dir else ModManager._dir_size(fp)
                ext = os.path.splitext(name)[1].lower()
                if ext == ".pak":
                    mod_type = "PAK"
                elif ext in (".zip", ".7z", ".rar"):
                    mod_type = "压缩包"
                elif is_dir:
                    mod_type = "文件夹"
                else:
                    mod_type = "文件"
                items.append({
                    "name": name,
                    "path": fp,
                    "size": size,
                    "isDir": is_dir,
                    "modType": mod_type,
                    "libraryKey": lib_key,
                    "categoryLabel": {"paks_mods": "~mods", "ue4ss_mods": "UE4SS",
                                     "palschema": "PalSchema"}[lib_key],
                })
        items.sort(key=lambda x: x["name"].lower())
        return items

    @classmethod
    def add(cls, src: str, lib_key: str | None = None) -> str | None:
        """从源路径添加 Mod 到仓库指定子目录；lib_key 为空则自动检测"""
        if lib_key is None:
            lib_key = ModManager.detect_mod_type(src)
            if lib_key not in cls.TYPE_DIRS:
                # 无法自动检测则让调用方决定
                return None
        dest_dir = cls._type_dir(lib_key)
        name = os.path.basename(src)
        dest = os.path.join(dest_dir, name)
        if os.path.exists(dest):
            return None
        try:
            if os.path.isdir(src):
                shutil.copytree(src, dest)
            else:
                shutil.copy2(src, dest)
            return name
        except Exception:
            return None

    @classmethod
    def delete(cls, name: str, lib_key: str | None = None) -> bool:
        """从仓库删除；不指定 lib_key 则搜索所有子目录"""
        if lib_key:
            path = os.path.join(cls._type_dir(lib_key), name)
            if os.path.exists(path):
                try:
                    if os.path.isdir(path): shutil.rmtree(path)
                    else: os.remove(path)
                    return True
                except OSError:
                    pass
            return False
        for k in cls.TYPE_DIRS:
            if cls.delete(name, k):
                return True
        return False

    @classmethod
    def find(cls, name: str) -> str | None:
        """查找 mod 所在的完整路径"""
        for lib_key in cls.TYPE_DIRS:
            p = os.path.join(cls._type_dir(lib_key), name)
            if os.path.exists(p):
                return p
        return None

    @classmethod
    def install_to(cls, name: str, target_dir: str, lib_key: str | None = None) -> str | list[str] | None:
        """从仓库安装 Mod 到目标目录"""
        if lib_key:
            src = os.path.join(cls._type_dir(lib_key), name)
        else:
            src = cls.find(name)
        if not src or not os.path.exists(src) or not os.path.isdir(target_dir):
            return None
        return ModManager.install(target_dir, src)

    @classmethod
    def summary(cls) -> dict:
        items = cls.list()
        return {
            "total": len(items),
            "totalSize": sum(i["size"] for i in items),
        }


# ═══════════════════════════════════════════════════════════
# Mod 备注管理
# ═══════════════════════════════════════════════════════════
class NotesManager:
    """Mod 备注持久化存储"""
    FILE = os.path.join(get_app_dir(), ".palworld_mod_notes.json")

    @classmethod
    def _load(cls) -> dict:
        if os.path.isfile(cls.FILE):
            try:
                with open(cls.FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    @classmethod
    def _save(cls, data: dict):
        try:
            with open(cls.FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    @classmethod
    def get(cls, tab_key: str, mod_name: str) -> str:
        """获取指定 mod 的备注，key 格式: "tab_key/mod_name" """
        data = cls._load()
        note_key = f"{tab_key}/{mod_name}"
        return data.get(note_key, "")

    @classmethod
    def set(cls, tab_key: str, mod_name: str, note: str):
        data = cls._load()
        note_key = f"{tab_key}/{mod_name}"
        if note.strip():
            data[note_key] = note.strip()
        elif note_key in data:
            del data[note_key]
        cls._save(data)

    @classmethod
    def get_all(cls, tab_key: str) -> dict:
        """获取某个 tab 下所有备注，返回 {mod_name: note}"""
        data = cls._load()
        prefix = f"{tab_key}/"
        result = {}
        for k, v in data.items():
            if k.startswith(prefix):
                result[k[len(prefix):]] = v
        return result

    @classmethod
    def delete(cls, tab_key: str, mod_name: str):
        cls.set(tab_key, mod_name, "")

    @classmethod
    def get_time(cls, tab_key: str, mod_name: str) -> str:
        """获取更新时间"""
        data = cls._load()
        return data.get(f"_time_{tab_key}/{mod_name}", "")

    @classmethod
    def set_time(cls, tab_key: str, mod_name: str, time_str: str):
        """设置更新时间"""
        data = cls._load()
        key = f"_time_{tab_key}/{mod_name}"
        if time_str.strip():
            data[key] = time_str.strip()
        elif key in data:
            del data[key]
        cls._save(data)

    @classmethod
    def get_all_times(cls, tab_key: str) -> dict:
        """获取某个 tab 下所有更新时间"""
        data = cls._load()
        prefix = f"_time_{tab_key}/"
        result = {}
        for k, v in data.items():
            if k.startswith(prefix):
                result[k[len(prefix):]] = v
        return result


# ═══════════════════════════════════════════════════════════
# Mod 管理
# ═══════════════════════════════════════════════════════════
class ModManager:
    """Mod 文件/目录管理"""

    # ── mods.txt 读写（UE4SS） ──

    @staticmethod
    def _read_mods_txt(path: str) -> list[dict]:
        """读取 mods.txt，返回行列表 [{name, enabled, is_comment, raw}]"""
        lines = []
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for raw in f:
                        raw = raw.rstrip("\n\r")
                        stripped = raw.strip()
                        if not stripped or stripped.startswith(";"):
                            lines.append({"name": "", "enabled": False,
                                         "is_comment": True, "raw": raw})
                            continue
                        # 匹配 "Name : 0" 或 "Name : 1"
                        m = re.match(r'^(.+?)\s*:\s*(\d)\s*$', stripped)
                        if m:
                            lines.append({
                                "name": m.group(1).strip(),
                                "enabled": m.group(2) == "1",
                                "is_comment": False,
                                "raw": raw,
                            })
                        else:
                            lines.append({"name": "", "enabled": False,
                                         "is_comment": True, "raw": raw})
            except Exception:
                pass
        return lines

    @staticmethod
    def _write_mods_txt(path: str, lines: list[dict]):
        """写回 mods.txt"""
        try:
            content = []
            for item in lines:
                if item["is_comment"]:
                    content.append(item["raw"])
                else:
                    val = "1" if item["enabled"] else "0"
                    content.append(f"{item['name']} : {val}")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(content))
        except Exception:
            pass

    @staticmethod
    def _mods_txt_path(mod_dir: str) -> str:
        return os.path.join(mod_dir, "mods.txt")

    # ── UE4SS 专用方法 ──

    @staticmethod
    def ue4ss_list_mods(mod_dir: str, exclude: set | None = None) -> list[dict]:
        """扫描 UE4SS Mods 目录，结合 mods.txt 确定启用状态"""
        if not os.path.isdir(mod_dir):
            return []
        mods_txt = ModManager._mods_txt_path(mod_dir)
        txt_entries = {e["name"]: e["enabled"]
                      for e in ModManager._read_mods_txt(mods_txt) if not e["is_comment"]}

        entries = []
        for name in os.listdir(mod_dir):
            if name == "mods.txt" or name == "mods.json":
                continue
            check_name = name[:-9] if name.endswith(".disabled") else name
            if exclude and check_name in exclude:
                continue

            full_path = os.path.join(mod_dir, name)
            is_dir = os.path.isdir(full_path)
            is_file = os.path.isfile(full_path)
            if not (is_dir or is_file):
                continue

            # mods.txt 决定启用状态，不存在则默认禁用
            enabled = txt_entries.get(check_name, False)

            size = 0
            if is_file:
                size = os.path.getsize(full_path)
            elif is_dir:
                size = ModManager._dir_size(full_path)
                # 跳过空目录（无实际文件内容）
                if size == 0 and ModManager._is_empty_dir(full_path):
                    continue

            entries.append({
                "name": check_name,
                "fullName": name,
                "path": full_path,
                "size": size,
                "enabled": enabled,
                "isDir": is_dir,
            })
        entries.sort(key=lambda e: e["name"].lower())
        return entries

    @staticmethod
    def ue4ss_toggle(mod_dir: str, mod_name: str) -> bool:
        """在 mods.txt 中切换 mod 启用/禁用"""
        mods_txt = ModManager._mods_txt_path(mod_dir)
        lines = ModManager._read_mods_txt(mods_txt)
        found = False
        for item in lines:
            if not item["is_comment"] and item["name"] == mod_name:
                item["enabled"] = not item["enabled"]
                found = True
                break
        if found:
            ModManager._write_mods_txt(mods_txt, lines)
        return found

    @staticmethod
    def ue4ss_set_enabled(mod_dir: str, mod_name: str, enabled: bool):
        """设置 mods.txt 中指定 mod 的状态"""
        mods_txt = ModManager._mods_txt_path(mod_dir)
        lines = ModManager._read_mods_txt(mods_txt)
        for item in lines:
            if not item["is_comment"] and item["name"] == mod_name:
                item["enabled"] = enabled
                break
        ModManager._write_mods_txt(mods_txt, lines)

    @staticmethod
    def ue4ss_batch_toggle(mod_dir: str, enable: bool) -> int:
        """批量启用/禁用所有 mods.txt 中的条目"""
        mods_txt = ModManager._mods_txt_path(mod_dir)
        lines = ModManager._read_mods_txt(mods_txt)
        count = 0
        for item in lines:
            if not item["is_comment"] and item["enabled"] != enable:
                item["enabled"] = enable
                count += 1
        if count:
            ModManager._write_mods_txt(mods_txt, lines)
        return count

    @staticmethod
    def ue4ss_delete_mod(mod_dir: str, mod_name: str) -> bool:
        """删除 mod 文件夹和 mods.txt 中的条目"""
        # 删除文件夹
        entry_path = os.path.join(mod_dir, mod_name)
        if os.path.isdir(entry_path):
            shutil.rmtree(entry_path)
        elif os.path.isfile(entry_path):
            os.remove(entry_path)
        elif os.path.isdir(os.path.join(mod_dir, mod_name + ".disabled")):
            shutil.rmtree(os.path.join(mod_dir, mod_name + ".disabled"))
        elif os.path.isfile(os.path.join(mod_dir, mod_name + ".disabled")):
            os.remove(os.path.join(mod_dir, mod_name + ".disabled"))
        else:
            return False

        # 删除 mods.txt 中的条目
        mods_txt = ModManager._mods_txt_path(mod_dir)
        lines = ModManager._read_mods_txt(mods_txt)
        new_lines = [e for e in lines if e["is_comment"] or e["name"] != mod_name]
        if len(new_lines) != len(lines):
            ModManager._write_mods_txt(mods_txt, new_lines)
        return True

    @staticmethod
    def ue4ss_install(mod_dir: str, src_path: str) -> str | list[str] | None:
        """安装 mod 文件夹/文件到 UE4SS Mods，并添加 mods.txt 条目"""
        if not os.path.isdir(mod_dir):
            return None
        if zipfile.is_zipfile(src_path):
            result = ModManager._install_zip(mod_dir, src_path)
            names = result if isinstance(result, list) else [result]
        else:
            result = ModManager._install_file(mod_dir, src_path)
            names = [result] if result else []

        # 为每个安装的项添加 mods.txt 条目（固定为启用）
        if names:
            mods_txt = ModManager._mods_txt_path(mod_dir)
            lines = ModManager._read_mods_txt(mods_txt)
            existing = {e["name"] for e in lines if not e["is_comment"]}
            for name in names:
                clean = name[:-9] if name.endswith(".disabled") else name
                if clean not in existing:
                    # 插入到 Keybinds 注释之前，或追加到末尾
                    insert_pos = len(lines)
                    for i, item in enumerate(lines):
                        if item["is_comment"] and "keybind" in item["raw"].lower():
                            insert_pos = i
                            break
                    lines.insert(insert_pos, {
                        "name": clean, "enabled": True,
                        "is_comment": False, "raw": "",
                    })
            ModManager._write_mods_txt(mods_txt, lines)
        return result

    @staticmethod
    def ue4ss_summary(mod_dir: str, exclude: set | None = None) -> dict:
        entries = ModManager.ue4ss_list_mods(mod_dir, exclude=exclude)
        total = len(entries)
        enabled = sum(1 for e in entries if e["enabled"])
        total_size = sum(e["size"] for e in entries)
        return {"total": total, "enabled": enabled, "disabled": total - enabled,
                "totalSize": total_size}

    @staticmethod
    def detect_mod_type(mod_path: str) -> str:
        """自动检测 Mod 应该安装到哪个游戏目录，返回 tab_key"""
        if not os.path.exists(mod_path):
            return "unknown"

        if os.path.isfile(mod_path):
            ext = os.path.splitext(mod_path)[1].lower()
            if ext == ".pak":
                return "paks_mods"
            if ext in (".zip", ".7z", ".rar"):
                try:
                    with zipfile.ZipFile(mod_path, 'r') as zf:
                        names = [n.lower() for n in zf.namelist()]
                    if any(n.endswith('.lua') for n in names):
                        return "ue4ss_mods"
                    if any(n.endswith('.jsonc') for n in names):
                        return "palschema"
                    if any(n.endswith('.pak') for n in names):
                        return "paks_mods"
                except Exception:
                    pass
                return "unknown"
            if ext in (".lua", ".dll"):
                return "ue4ss_mods"
            if ext == ".jsonc":
                return "palschema"
            return "unknown"

        # 文件夹深度扫描
        try:
            all_files = []
            for _, _, filenames in os.walk(mod_path):
                all_files.extend(f.lower() for f in filenames)
        except OSError:
            return "unknown"

        has_lua = any(f.endswith('.lua') for f in all_files)
        has_jsonc = any(f.endswith('.jsonc') for f in all_files)
        has_pak = any(f.endswith('.pak') for f in all_files)
        has_dll = any(f.endswith('.dll') for f in all_files)

        if has_jsonc and not has_lua:
            return "palschema"
        if has_lua or has_dll:
            return "ue4ss_mods"
        if has_pak:
            return "paks_mods"
        return "unknown"

    # ── 通用方法 ──

    @staticmethod
    def list_mods(mod_dir: str, exclude: set | None = None) -> list[dict]:
        """扫描目录，返回所有条目；exclude 为要过滤掉的名称集合"""
        if not os.path.isdir(mod_dir):
            return []
        entries = []
        for name in os.listdir(mod_dir):
            # 过滤系统文件
            check_name = name[:-9] if name.endswith(".disabled") else name
            if exclude and check_name in exclude:
                continue

            full_path = os.path.join(mod_dir, name)
            is_dir = os.path.isdir(full_path)
            is_file = os.path.isfile(full_path)
            if not (is_dir or is_file):
                continue

            if name.endswith(".disabled"):
                clean_name = name[:-9]
                enabled = False
            else:
                clean_name = name
                enabled = True

            size = 0
            if is_file:
                size = os.path.getsize(full_path)
            else:
                size = ModManager._dir_size(full_path)
                # 跳过空目录
                if size == 0 and ModManager._is_empty_dir(full_path):
                    continue

            entries.append({
                "name": clean_name,
                "fullName": name,
                "path": full_path,
                "size": size,
                "enabled": enabled,
                "isDir": is_dir,
            })
        entries.sort(key=lambda e: e["name"].lower())
        return entries

    @staticmethod
    def _dir_size(path: str) -> int:
        total = 0
        try:
            for dirpath, _, filenames in os.walk(path):
                for f in filenames:
                    try:
                        total += os.path.getsize(os.path.join(dirpath, f))
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    @staticmethod
    def _is_empty_dir(path: str) -> bool:
        """检查目录是否为空（无文件）"""
        try:
            for _, _, filenames in os.walk(path):
                if filenames:
                    return False
        except OSError:
            pass
        return True

    @staticmethod
    def toggle(mod_dir: str, entry: dict) -> dict | None:
        if entry["enabled"]:
            new_name = entry["name"] + ".disabled"
        else:
            new_name = entry["name"]
        new_path = os.path.join(mod_dir, new_name)
        if os.path.exists(new_path):
            return None
        try:
            os.rename(entry["path"], new_path)
            entry["path"] = new_path
            entry["fullName"] = new_name
            entry["enabled"] = not entry["enabled"]
            return entry
        except OSError:
            return None

    @staticmethod
    def delete(mod_dir: str, entry: dict) -> bool:
        try:
            if entry["isDir"]:
                shutil.rmtree(entry["path"])
            else:
                os.remove(entry["path"])
            return True
        except OSError:
            return False

    @staticmethod
    def enable_all(mod_dir: str) -> int:
        count = 0
        for e in ModManager.list_mods(mod_dir):
            if not e["enabled"]:
                if ModManager.toggle(mod_dir, e):
                    count += 1
        return count

    @staticmethod
    def disable_all(mod_dir: str) -> int:
        count = 0
        for e in ModManager.list_mods(mod_dir):
            if e["enabled"]:
                if ModManager.toggle(mod_dir, e):
                    count += 1
        return count

    @staticmethod
    def summary(mod_dir: str, exclude: set | None = None) -> dict:
        entries = ModManager.list_mods(mod_dir, exclude=exclude)
        total = len(entries)
        enabled = sum(1 for e in entries if e["enabled"])
        total_size = sum(e["size"] for e in entries)
        return {"total": total, "enabled": enabled, "disabled": total - enabled,
                "totalSize": total_size}

    @staticmethod
    def install(mod_dir: str, src_path: str) -> str | list[str] | None:
        if not os.path.isdir(mod_dir):
            return None
        if zipfile.is_zipfile(src_path):
            return ModManager._install_zip(mod_dir, src_path)
        else:
            return ModManager._install_file(mod_dir, src_path)

    @staticmethod
    def _install_file(mod_dir: str, src: str) -> str | None:
        basename = os.path.basename(src)
        if basename.endswith(".disabled"):
            basename = basename[:-9]
        dest = os.path.join(mod_dir, basename)
        if os.path.exists(dest):
            return None
        if os.path.isdir(src):
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
        return basename

    @staticmethod
    def _install_zip(mod_dir: str, zip_path: str) -> list[str]:
        installed = []
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                for entry in zf.namelist():
                    if entry.endswith("/") or entry.endswith("\\"):
                        continue
                    basename = os.path.basename(entry)
                    if basename.endswith(".disabled"):
                        basename = basename[:-9]
                    dest = os.path.join(mod_dir, basename)
                    if os.path.exists(dest):
                        continue
                    parent_dir = os.path.dirname(entry)
                    if parent_dir:
                        dest_dir = os.path.join(mod_dir, parent_dir)
                        os.makedirs(dest_dir, exist_ok=True)
                        dest = os.path.join(dest_dir, basename)
                    with zf.open(entry) as src:
                        with open(dest, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                    installed.append(basename)
        except zipfile.BadZipFile:
            pass
        return installed


# ═══════════════════════════════════════════════════════════
# 设置
# ═══════════════════════════════════════════════════════════
class Settings:
    FILE = os.path.join(get_app_dir(), ".palworld_mod_mgr_settings.json")
    DEFAULTS = {
        "game_root": "",
        "mod_dirs": {},
        "active_tab": 0,
        "window_geometry": "1100x700",
        "ue4ss_hide_system": True,
        "nexus_api_key": "",
    }

    @classmethod
    def load(cls) -> dict:
        if os.path.isfile(cls.FILE):
            try:
                with open(cls.FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    for k, v in cls.DEFAULTS.items():
                        data.setdefault(k, v)
                    return data
            except Exception:
                pass
        return dict(cls.DEFAULTS)

    @classmethod
    def save(cls, data: dict):
        try:
            with open(cls.FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════
# 主题
# ═══════════════════════════════════════════════════════════
class Theme:
    BG = "#1e1e2e"
    BG_SECONDARY = "#2a2a3c"
    BG_TERTIARY = "#33334d"
    FG = "#cdd6f4"
    FG_MUTED = "#6c7086"
    ACCENT = "#89b4fa"
    ACCENT_HOVER = "#74c7ec"
    GREEN = "#a6e3a1"
    RED = "#f38ba8"
    YELLOW = "#f9e2af"
    ORANGE = "#fab387"
    ENABLED_BG = "#1e3a1e"
    DISABLED_BG = "#3a1e1e"
    ENTRY_BG = "#313244"
    BUTTON_BG = "#45475a"
    BUTTON_ACTIVE = "#585b70"
    PROGRESS_BG = "#313244"
    PROGRESS_FILL = "#89b4fa"
    TAB_BG = "#252536"
    TAB_ACTIVE = "#1e1e2e"
    NOTE_COLOR = "#f9e2af"


def format_size(size_bytes: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


def center_window(window, width, height):
    screen_w = window.winfo_screenwidth()
    screen_h = window.winfo_screenheight()
    window.geometry(f"{width}x{height}+{max(0,(screen_w-width)//2)}+{max(0,(screen_h-height)//2)}")


def show_note_dialog(parent, title, old_note, save_callback, readonly=False):
    """统一的备注查看/编辑对话框，支持长文本"""
    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.configure(bg=Theme.BG)
    dlg.transient(parent)
    dlg.grab_set()
    dlg.resizable(True, True)
    dlg.minsize(480, 300)

    # 顶部标题
    top = ttk.Frame(dlg)
    top.pack(fill="x", padx=15, pady=(12, 5))
    ttk.Label(top, text=title, style="Heading.TLabel",
             background=Theme.BG).pack(side="left")
    # 字数统计
    count_var = tk.StringVar(value=f"{len(old_note)} 字")
    ttk.Label(top, textvariable=count_var, style="Muted.TLabel",
             background=Theme.BG).pack(side="right")

    # 内容区域
    inner = ttk.Frame(dlg)
    inner.pack(padx=15, pady=(5, 10), fill="both", expand=True)

    text = tk.Text(inner, height=12, width=60,
                   bg=Theme.ENTRY_BG, fg=Theme.FG,
                   insertbackground=Theme.FG,
                   font=("Microsoft YaHei UI", 10),
                   relief="flat", borderwidth=4,
                   wrap="word")
    text.insert("1.0", old_note)

    scrollbar = ttk.Scrollbar(inner, orient="vertical", command=text.yview)
    text.configure(yscrollcommand=scrollbar.set)
    text.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")

    if readonly:
        text.configure(state="disabled")
        # 只读模式：将滚动到底部
        text.see("end")

    # 字数实时更新
    def update_count(event=None):
        content = text.get("1.0", "end-1c")
        count_var.set(f"{len(content)} 字")

    if not readonly:
        text.bind("<KeyRelease>", update_count)

    # 按钮
    btn_frame = ttk.Frame(dlg)
    btn_frame.pack(pady=(0, 12))

    def save():
        new = text.get("1.0", "end-1c").strip()
        dlg.destroy()
        save_callback(new)

    def do_clear():
        if messagebox.askyesno("确认清除", "确定要清除备注内容吗？", parent=dlg):
            dlg.destroy()
            save_callback("")

    if not readonly:
        ttk.Button(btn_frame, text="💾 保存", command=save,
                  style="Accent.TButton").pack(side="left", padx=5)
        ttk.Button(btn_frame, text="🗑 清除", command=do_clear,
                  style="Danger.TButton").pack(side="left", padx=5)
    ttk.Button(btn_frame, text="关闭" if readonly else "取消",
              command=dlg.destroy).pack(side="left", padx=5)

    # 快捷键
    if not readonly:
        dlg.bind("<Control-Return>", lambda e: save())
    dlg.bind("<Escape>", lambda e: dlg.destroy())

    center_window(dlg, 580, 420)
    if not readonly:
        text.focus_set()
    dlg.wait_window()


def pick_datetime(parent, title, old_value):
    """日期选择器——返回 'YYYY-MM-DD' 或 ''"""
    from datetime import datetime
    result = [old_value]

    # 默认值：旧值或今天
    now = datetime.now()
    y_default, m_default, d_default = str(now.year), f"{now.month:02d}", f"{now.day:02d}"
    if old_value:
        m = re.match(r'(\d{4})-(\d{2})-(\d{2})', old_value.strip())
        if m:
            y_default, m_default, d_default = m.group(1), m.group(2), m.group(3)

    dlg = tk.Toplevel(parent)
    dlg.title(title)
    dlg.configure(bg=Theme.BG)
    dlg.transient(parent)
    dlg.grab_set()
    dlg.resizable(False, False)

    # 卡片式内容区
    card = ttk.Frame(dlg, style="Card.TFrame")
    card.pack(padx=15, pady=15, ipadx=15, ipady=10)

    ttk.Label(card, text=title, style="Heading.TLabel",
             background=Theme.BG_SECONDARY).pack(pady=(5, 12))

    # 日期行 —— 年 / 月 / 日 并排
    row = ttk.Frame(card)
    row.pack()
    row.configure(style="Card.TFrame")

    years = [str(y) for y in range(2024, 2031)]
    months = [f"{m:02d}" for m in range(1, 13)]
    days = [f"{d:02d}" for d in range(1, 32)]

    y_var = tk.StringVar(value=y_default)
    m_var = tk.StringVar(value=m_default)
    d_var = tk.StringVar(value=d_default)

    opts = {"state": "readonly", "width": 5,
            "font": ("Microsoft YaHei UI", 14),
            "justify": "center"}

    ttk.Label(row, text="📅", background=Theme.BG_SECONDARY,
             font=("Segoe UI Emoji", 18)).pack(side="left", padx=(0, 8))

    y_cb = ttk.Combobox(row, textvariable=y_var, values=years, **opts)
    y_cb.pack(side="left")
    ttk.Label(row, text=" 年  ", background=Theme.BG_SECONDARY,
             font=("Microsoft YaHei UI", 11)).pack(side="left")

    m_cb = ttk.Combobox(row, textvariable=m_var, values=months, **opts)
    m_cb.pack(side="left")
    ttk.Label(row, text=" 月  ", background=Theme.BG_SECONDARY,
             font=("Microsoft YaHei UI", 11)).pack(side="left")

    d_cb = ttk.Combobox(row, textvariable=d_var, values=days, **opts)
    d_cb.pack(side="left")
    ttk.Label(row, text=" 日", background=Theme.BG_SECONDARY,
             font=("Microsoft YaHei UI", 11)).pack(side="left")

    # ── 按钮行 ──
    btn_row = ttk.Frame(card)
    btn_row.pack(pady=(15, 5))

    def confirm():
        result[0] = f"{y_var.get()}-{m_var.get()}-{d_var.get()}"
        dlg.destroy()

    ttk.Button(btn_row, text="✅ 确定", command=confirm,
              style="Accent.TButton").pack(side="left", padx=4)
    ttk.Button(btn_row, text="清空",
              command=lambda: (result.__setitem__(0, ""), dlg.destroy())).pack(side="left", padx=4)
    ttk.Button(btn_row, text="取消",
              command=dlg.destroy).pack(side="left", padx=4)

    dlg.bind("<Escape>", lambda e: dlg.destroy())

    center_window(dlg, 360, 200)
    dlg.wait_window()
    return result[0]


# ═══════════════════════════════════════════════════════════
# 单个 Mod 目录面板（Tab 内容）
# ═══════════════════════════════════════════════════════════
class ModTabPanel:
    """封装一个 Mod 目录的 Treeview + 操作按钮"""

    def __init__(self, parent, tab_key: str, label: str, hint: str, dir_path: str,
                 on_status=None, exclude: set | None = None, hide_system_var=None,
                 ue4ss_mode: bool = False):
        self._app = None  # 由 PalworldModManager 设置
        self.tab_key = tab_key
        self.label = label
        self.hint = hint
        self.dir_path = dir_path
        self.entries = []
        self.on_status = on_status
        self.exclude = exclude
        self.hide_system_var = hide_system_var
        self.ue4ss_mode = ue4ss_mode        # True = 通过 mods.txt 控制，False = 重命名控制

        frame = ttk.Frame(parent)
        self.frame = frame

        # ── 头部 ──
        hdr = ttk.Frame(frame)
        hdr.pack(fill="x", pady=(0, 5))
        ttk.Label(hdr, text=f"{label}", style="Heading.TLabel").pack(side="left")

        # 系统文件过滤开关（仅 UE4SS tab 显示）
        if hide_system_var is not None and exclude:
            sys_count = len(exclude)
            self.filter_cb = ttk.Checkbutton(
                hdr, text=f"隐藏 {sys_count} 个系统文件",
                variable=hide_system_var,
                command=self.refresh
            )
            self.filter_cb.pack(side="left", padx=15)

        self.summary_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self.summary_var,
                 style="Muted.TLabel").pack(side="right", padx=5)

        btn_bar = ttk.Frame(hdr)
        btn_bar.pack(side="right", padx=10)
        ttk.Button(btn_bar, text="全部启用",
                  command=self._enable_all).pack(side="left", padx=2)
        ttk.Button(btn_bar, text="全部禁用",
                  command=self._disable_all).pack(side="left", padx=2)

        # ── 备注提示 ──
        note_info = ttk.Frame(frame)
        note_info.pack(fill="x", pady=(0, 2))
        ttk.Label(note_info, text="💡 右键 Mod →「编辑备注」为 Mod 添加功能说明",
                 style="Muted.TLabel").pack(side="left")

        # ── Tree ──
        list_f = ttk.Frame(frame)
        list_f.pack(fill="both", expand=True)

        cols = ("type_icon", "enabled_status", "name", "size", "note", "update_time", "actions")
        tree = ttk.Treeview(list_f, columns=cols, show="headings", selectmode="browse")
        tree.heading("type_icon", text="")
        tree.heading("enabled_status", text="状态")
        tree.heading("name", text="名称")
        tree.heading("size", text="大小")
        tree.heading("note", text="备注")
        tree.heading("update_time", text="更新时间")
        tree.heading("actions", text="操作")

        tree.column("type_icon", width=30, anchor="center")
        tree.column("enabled_status", width=60, anchor="center")
        tree.column("name", width=180)
        tree.column("size", width=70, anchor="center")
        tree.column("note", width=130)
        tree.column("update_time", width=90, anchor="center")
        tree.column("actions", width=100, anchor="center")

        sb = ttk.Scrollbar(list_f, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        tree.tag_configure("enabled", background=Theme.ENABLED_BG)
        tree.tag_configure("disabled", background=Theme.DISABLED_BG)
        tree.tag_configure("has_note", foreground=Theme.NOTE_COLOR)

        tree.bind("<Double-1>", self._on_double)
        tree.bind("<Button-1>", self._on_click)
        tree.bind("<Button-3>", self._on_right_click)

        self.tree = tree

        # 右键菜单
        self.rclick_menu = tk.Menu(tree, tearoff=0,
                                   bg=Theme.BG_SECONDARY, fg=Theme.FG,
                                   activebackground=Theme.ACCENT,
                                   activeforeground=Theme.BG)
        self.rclick_menu.add_command(label="启用 / 禁用", command=self._toggle_selected)
        self.rclick_menu.add_command(label="✏️ 编辑备注", command=self._edit_note)
        self.rclick_menu.add_command(label="👁 查看备注", command=self._view_note)
        self.rclick_menu.add_command(label="🕐 设置更新时间", command=self._set_update_time)
        self.rclick_menu.add_command(label="在文件夹中显示", command=self._reveal)
        self.rclick_menu.add_separator()
        self.rclick_menu.add_command(label="删除", command=self._delete_selected)

    def _get_exclude(self) -> set | None:
        if self.hide_system_var is not None and self.hide_system_var.get():
            return self.exclude
        return None

    def set_dir(self, path: str):
        self.dir_path = path
        self.refresh()

    def refresh(self):
        tree = self.tree
        tree.delete(*tree.get_children())

        if not self.dir_path or not os.path.isdir(self.dir_path):
            self.entries = []
            self.summary_var.set("目录不存在")
            return

        exclude = self._get_exclude()

        if self.ue4ss_mode:
            self.entries = ModManager.ue4ss_list_mods(self.dir_path, exclude=exclude)
            s = ModManager.ue4ss_summary(self.dir_path, exclude=exclude)
        else:
            self.entries = ModManager.list_mods(self.dir_path, exclude=exclude)
            s = ModManager.summary(self.dir_path, exclude=exclude)

        # 加载备注和时间
        notes = NotesManager.get_all(self.tab_key)
        times = NotesManager.get_all_times(self.tab_key)

        for i, e in enumerate(self.entries):
            icon = "📁" if e["isDir"] else "📄"
            st = "✅ 启用" if e["enabled"] else "⛔ 禁用"
            note_text = notes.get(e["name"], "")
            note_display = (note_text[:16] + "…") if len(note_text) > 16 else note_text
            time_str = times.get(e["name"], "")

            tag = "enabled" if e["enabled"] else "disabled"
            tags = (tag,)
            if note_text:
                tags = (tag, "has_note")

            tree.insert("", "end", iid=str(i), values=(
                icon, st, e["name"], format_size(e["size"]),
                note_display, time_str, "切换 | 删除"
            ), tags=tags)

        if self.ue4ss_mode:
            s = ModManager.ue4ss_summary(self.dir_path, exclude=exclude)
        else:
            s = ModManager.summary(self.dir_path, exclude=exclude)
        self.summary_var.set(
            f"共 {s['total']} | 启用 {s['enabled']} | 禁用 {s['disabled']} | {format_size(s['totalSize'])}"
        )

    # ── events ──
    def _current_entry(self) -> tuple[int, dict] | None:
        sel = self.tree.selection()
        if not sel:
            return None
        idx = int(sel[0])
        if idx >= len(self.entries):
            return None
        return idx, self.entries[idx]

    def _on_double(self, event):
        region = self.tree.identify_region(event.x, event.y)
        col = self.tree.identify_column(event.x)
        if col == "#5":  # 备注列 - 双击编辑备注
            self._edit_note()
        elif col == "#6":  # 更新时间列
            self._set_update_time()
        else:
            self._toggle_selected()

    def _on_click(self, event):
        tree = self.tree
        region = tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        col = tree.identify_column(event.x)
        if col == "#7":  # 操作列
            self._toggle_selected()
        elif col == "#5":  # 备注列
            self._edit_note()
        elif col == "#6":  # 更新时间列
            self._set_update_time()

    def _on_right_click(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self.rclick_menu.post(event.x_root, event.y_root)

    def _toggle_selected(self):
        cur = self._current_entry()
        if not cur:
            return
        idx, entry = cur
        if not self.dir_path:
            return

        if self.ue4ss_mode:
            # 通过 mods.txt 切换
            ModManager.ue4ss_set_enabled(self.dir_path, entry["name"],
                                        not entry["enabled"])
            entry["enabled"] = not entry["enabled"]
            self.entries[idx] = entry
            self.refresh()
            s = "启用" if entry["enabled"] else "禁用"
            if self.on_status:
                self.on_status(f"已{s}: {entry['name']}")
        else:
            result = ModManager.toggle(self.dir_path, entry)
            if result:
                self.entries[idx] = result
                self.refresh()
                s = "启用" if result["enabled"] else "禁用"
                if self.on_status:
                    self.on_status(f"已{s}: {result['name']}")
            else:
                messagebox.showwarning("操作失败", "切换失败，目标已存在")

    def _delete_selected(self):
        cur = self._current_entry()
        if not cur:
            return
        idx, entry = cur
        if messagebox.askyesno("确认删除",
                              f"确定要删除:\n{entry['name']}？\n\n此操作不可撤销！"):
            if self.ue4ss_mode:
                success = ModManager.ue4ss_delete_mod(self.dir_path, entry["name"])
            else:
                success = ModManager.delete(self.dir_path, entry)
            if success:
                NotesManager.delete(self.tab_key, entry["name"])
                if self.on_status:
                    self.on_status(f"已删除: {entry['name']}")
                self.refresh()
            else:
                messagebox.showerror("删除失败", "无法删除")

    def _reveal(self):
        cur = self._current_entry()
        if cur and IS_WINDOWS:
            os.startfile(os.path.dirname(cur[1]["path"]))

    def _edit_note(self):
        """编辑选中 Mod 的备注"""
        cur = self._current_entry()
        if not cur:
            return
        idx, entry = cur
        mod_name = entry["name"]
        old_note = NotesManager.get(self.tab_key, mod_name)

        def save(new_note):
            NotesManager.set(self.tab_key, mod_name, new_note)
            # 无条件同步备注到仓库
            NotesManager.set("_library_", mod_name, new_note)
            # 刷新两侧 UI
            self.refresh()
            main_app = self._app
            if main_app and hasattr(main_app, "library_panel"):
                main_app.library_panel.refresh()
            if self.on_status:
                self.on_status(f"已更新备注: {mod_name}")

        show_note_dialog(self.tree.winfo_toplevel(),
                        f"编辑备注 - {mod_name}", old_note, save)

    def _view_note(self):
        """查看选中 Mod 的备注（只读）"""
        cur = self._current_entry()
        if not cur:
            return
        idx, entry = cur
        mod_name = entry["name"]
        old_note = NotesManager.get(self.tab_key, mod_name)
        if not old_note:
            messagebox.showinfo("无备注", f"{mod_name} 暂无备注内容")
            return

        def noop(_):
            pass

        show_note_dialog(self.tree.winfo_toplevel(),
                        f"查看备注 - {mod_name}", old_note, noop, readonly=True)

    def _set_update_time(self):
        """时间选择器设置更新时间"""
        cur = self._current_entry()
        if not cur:
            return
        idx, entry = cur
        mod_name = entry["name"]
        old_time = NotesManager.get_time(self.tab_key, mod_name)
        new_time = pick_datetime(self.tree.winfo_toplevel(),
                                f"设置更新时间 - {mod_name}", old_time)
        if new_time is not None and new_time != old_time:
            NotesManager.set_time(self.tab_key, mod_name, new_time)
            # 无条件同步时间到仓库
            NotesManager.set_time("_library_", mod_name, new_time)
            self.refresh()
            main_app = self._app
            if main_app and hasattr(main_app, "library_panel"):
                main_app.library_panel.refresh()

    def _enable_all(self):
        if self.dir_path:
            if self.ue4ss_mode:
                n = ModManager.ue4ss_batch_toggle(self.dir_path, enable=True)
            else:
                n = ModManager.enable_all(self.dir_path)
            self.refresh()
            if self.on_status:
                self.on_status(f"已启用 {n} 个")

    def _disable_all(self):
        if self.dir_path:
            if self.ue4ss_mode:
                n = ModManager.ue4ss_batch_toggle(self.dir_path, enable=False)
            else:
                n = ModManager.disable_all(self.dir_path)
            self.refresh()
            if self.on_status:
                self.on_status(f"已禁用 {n} 个")


# ═══════════════════════════════════════════════════════════
# 主窗口
# ═══════════════════════════════════════════════════════════
class LibraryTabPanel:
    """Mod 仓库独立标签页（与游戏目录同级）"""

    def __init__(self, parent, on_status=None):
        self._app = None  # 由 PalworldModManager 设置
        self.tab_key = "_library_"
        self.entries = []
        self.on_status = on_status

        frame = ttk.Frame(parent)
        self.frame = frame

        # 头部
        hdr = ttk.Frame(frame)
        hdr.pack(fill="x", pady=(0, 5))
        ttk.Label(hdr, text="📦 Mod 仓库", style="Heading.TLabel").pack(side="left")
        self.summary_var = tk.StringVar(value="")
        ttk.Label(hdr, textvariable=self.summary_var,
                 style="Muted.TLabel").pack(side="right", padx=5)

        # 操作提示
        ttk.Label(frame, text="💡 右键 Mod →「📤 安装到当前游戏标签页」或「✏️ 编辑备注」",
                 style="Muted.TLabel").pack(fill="x", pady=(0, 5))

        # 操作按钮
        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x", pady=(0, 5))
        btn_row.columnconfigure(0, weight=1)
        btn_row.columnconfigure(1, weight=1)
        btn_row.columnconfigure(2, weight=1)
        btn_row.columnconfigure(3, weight=1)
        ttk.Button(btn_row, text="📥 添加文件",
                  command=self._add_files).grid(row=0, column=0, padx=2, sticky="ew")
        ttk.Button(btn_row, text="📁 添加文件夹",
                  command=self._add_folder).grid(row=0, column=1, padx=2, sticky="ew")
        ttk.Button(btn_row, text="💾 备份当前选中",
                  command=self._backup_selected).grid(row=0, column=2, padx=2, sticky="ew")
        ttk.Button(btn_row, text="📂 打开文件夹",
                  command=lambda: os.startfile(ModLibrary._base_dir()) if IS_WINDOWS else None
                  ).grid(row=0, column=3, padx=2, sticky="ew")

        # 列表
        list_f = ttk.Frame(frame)
        list_f.pack(fill="both", expand=True)

        cols = ("type_icon", "enabled_status", "name", "size", "note", "update_time", "actions")
        tree = ttk.Treeview(list_f, columns=cols, show="headings", selectmode="browse")
        tree.heading("type_icon", text="")
        tree.heading("enabled_status", text="状态")
        tree.heading("name", text="名称")
        tree.heading("size", text="大小")
        tree.heading("note", text="备注")
        tree.heading("update_time", text="更新时间")
        tree.heading("actions", text="操作")

        tree.column("type_icon", width=30, anchor="center")
        tree.column("enabled_status", width=60, anchor="center")
        tree.column("name", width=200)
        tree.column("size", width=70, anchor="center")
        tree.column("note", width=140)
        tree.column("update_time", width=90, anchor="center")
        tree.column("actions", width=100, anchor="center")

        sb = ttk.Scrollbar(list_f, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        tree.tag_configure("has_note", foreground=Theme.NOTE_COLOR)

        tree.bind("<Double-1>", self._on_double)
        tree.bind("<Button-1>", self._on_click)
        tree.bind("<Button-3>", self._on_right_click)

        self.tree = tree

        # 右键菜单
        self.rclick_menu = tk.Menu(tree, tearoff=0,
                                   bg=Theme.BG_SECONDARY, fg=Theme.FG,
                                   activebackground=Theme.ACCENT,
                                   activeforeground=Theme.BG)
        self.rclick_menu.add_command(label="📤 安装到当前游戏标签页",
                                     command=self._install_to_active_tab)
        self.rclick_menu.add_command(label="✏️ 编辑备注",
                                     command=self._edit_note)
        self.rclick_menu.add_command(label="👁 查看备注",
                                     command=self._view_note)
        self.rclick_menu.add_command(label="🕐 设置更新时间",
                                     command=self._set_update_time)
        self.rclick_menu.add_command(label="📂 打开仓库文件夹",
                                     command=lambda: os.startfile(ModLibrary._base_dir()) if IS_WINDOWS else None)
        self.rclick_menu.add_separator()
        self.rclick_menu.add_command(label="🗑 删除",
                                     command=self._delete)

    def refresh(self):
        tree = self.tree
        tree.delete(*tree.get_children())
        self.entries = ModLibrary.list()
        notes = NotesManager.get_all(self.tab_key)
        times = NotesManager.get_all_times(self.tab_key)

        # 获取游戏目录以检测安装状态
        installed_names = self._get_installed_mod_names()

        for i, item in enumerate(self.entries):
            icon = "📁" if item["isDir"] else "📄"
            note = notes.get(item["name"], "")
            note_display = (note[:20] + "…") if len(note) > 20 else note
            time_str = times.get(item["name"], "")
            tags = ("has_note",) if note else ()

            # 检查是否已安装
            status = "✅ 已安装" if item["name"] in installed_names else "—"

            tree.insert("", "end", iid=str(i), values=(
                icon, status, f"[{item['categoryLabel']}] {item['name']}",
                format_size(item["size"]), note_display, time_str, "安装 | 删除"
            ), tags=tags)
        s = ModLibrary.summary()
        self.summary_var.set(
            f"共 {s['total']} 项 | {format_size(s['totalSize'])}"
        )

    def _get_installed_mod_names(self) -> set:
        """获取所有已安装的游戏 Mod 名称"""
        names = set()
        main_app = self._app
        if main_app and hasattr(main_app, "mod_dirs"):
            for key, cfg in main_app.mod_dirs.items():
                path = cfg.get("path", "")
                if not path or not os.path.isdir(path):
                    continue
                try:
                    for name in os.listdir(path):
                        clean = name[:-9] if name.endswith(".disabled") else name
                        names.add(clean)
                except OSError:
                    pass
        return names

    def _current_entry(self):
        sel = self.tree.selection()
        if not sel:
            return None
        idx = int(sel[0])
        if idx >= len(self.entries):
            return None
        return idx, self.entries[idx]

    def _on_double(self, event):
        col = self.tree.identify_column(event.x)
        if col == "#5":
            self._edit_note()
        elif col == "#6":
            self._set_update_time()
        else:
            self._install_to_active_tab()

    def _on_click(self, event):
        tree = self.tree
        if tree.identify_region(event.x, event.y) != "cell":
            return
        col = tree.identify_column(event.x)
        if col == "#7":
            self._install_to_active_tab()
        elif col == "#5":
            self._edit_note()
        elif col == "#6":
            self._set_update_time()

    def _on_right_click(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self.rclick_menu.post(event.x_root, event.y_root)

    def _install_to_active_tab(self):
        cur = self._current_entry()
        if not cur:
            return
        _, item = cur
        name = item["name"]
        # 直接使用 item 中已有的 path 和 libraryKey
        main_app = self._app

        if hasattr(main_app, "_library_install_to_target"):
            main_app._library_install_to_target(self, name,
                                                item.get("libraryKey", "unknown"))

    def _edit_note(self):
        cur = self._current_entry()
        if not cur:
            return
        _, item = cur
        mod_name = item["name"]
        old = NotesManager.get(self.tab_key, mod_name)

        def save(new_note):
            NotesManager.set(self.tab_key, mod_name, new_note)
            # 无条件同步备注到所有游戏标签页
            for game_key in ["paks_mods", "ue4ss_mods", "palschema"]:
                NotesManager.set(game_key, mod_name, new_note)
            # 刷新所有 UI
            self.refresh()
            main_app = self._app
            if main_app and hasattr(main_app, "tabs"):
                for game_key in ["paks_mods", "ue4ss_mods", "palschema"]:
                    if game_key in main_app.tabs:
                        main_app.tabs[game_key].refresh()
            if self.on_status:
                self.on_status(f"已更新备注: {mod_name}")

        show_note_dialog(self.tree.winfo_toplevel(),
                        f"编辑备注 - {mod_name}", old, save)

    def _view_note(self):
        cur = self._current_entry()
        if not cur:
            return
        _, item = cur
        mod_name = item["name"]
        old = NotesManager.get(self.tab_key, mod_name)
        if not old:
            messagebox.showinfo("无备注", f"{mod_name} 暂无备注内容")
            return
        show_note_dialog(self.tree.winfo_toplevel(),
                        f"查看备注 - {mod_name}", old, lambda _: None, readonly=True)

    def _set_update_time(self):
        """时间选择器设置更新时间"""
        cur = self._current_entry()
        if not cur:
            return
        _, item = cur
        mod_name = item["name"]
        old_time = NotesManager.get_time(self.tab_key, mod_name)
        new_time = pick_datetime(self.tree.winfo_toplevel(),
                                f"设置更新时间 - {mod_name}", old_time)
        if new_time is not None and new_time != old_time:
            NotesManager.set_time(self.tab_key, mod_name, new_time)
            # 无条件同步时间到所有游戏标签页
            for game_key in ["paks_mods", "ue4ss_mods", "palschema"]:
                NotesManager.set_time(game_key, mod_name, new_time)
            # 刷新所有 UI
            self.refresh()
            main_app = self._app
            if main_app and hasattr(main_app, "tabs"):
                for game_key in ["paks_mods", "ue4ss_mods", "palschema"]:
                    if game_key in main_app.tabs:
                        main_app.tabs[game_key].refresh()
            if self.on_status:
                self.on_status(f"已设置更新时间: {mod_name}")

    def _delete(self):
        cur = self._current_entry()
        if not cur:
            return
        _, item = cur
        if messagebox.askyesno("确认删除",
                              f"从仓库中删除:\n{item['name']}？"):
            ModLibrary.delete(item["name"], item.get("libraryKey"))
            self.refresh()
            if self.on_status:
                self.on_status(f"已删除: {item['name']}")

    def _add_files(self):
        """添加文件到仓库"""
        files = filedialog.askopenfilenames(
            title="选择要添加到仓库的 Mod 文件",
            filetypes=[
                ("所有 Mod 文件", "*.pak *.zip *.7z *.rar *.lua *.dll *.json"),
                ("PAK 文件", "*.pak"),
                ("ZIP 压缩包", "*.zip"),
                ("所有文件", "*.*"),
            ]
        )
        if not files:
            return
        added = []
        failed = []
        for f in files:
            lib_key = ModManager.detect_mod_type(f)
            if lib_key not in ModLibrary.TYPE_DIRS:
                lib_key = "paks_mods"
            name = ModLibrary.add(f, lib_key)
            if name:
                added.append(name)
            else:
                failed.append(os.path.basename(f))
        self.refresh()
        if added:
            self._notify(f"已添加到仓库: {len(added)} 项")
        if failed:
            messagebox.showwarning("部分失败",
                                  "以下文件添加失败（可能重名）：\n" + "\n".join(failed))

    def _add_folder(self):
        """添加文件夹到仓库"""
        path = filedialog.askdirectory(title="选择要添加到仓库的 Mod 文件夹")
        if not path:
            return
        lib_key = ModManager.detect_mod_type(path)
        if lib_key not in ModLibrary.TYPE_DIRS:
            lib_key = "paks_mods"
        name = ModLibrary.add(path, lib_key)
        self.refresh()
        if name:
            self._notify(f"已添加到仓库: {name}")
        else:
            messagebox.showwarning("添加失败",
                                  f"文件夹添加失败（可能重名）：\n{os.path.basename(path)}")

    def _backup_selected(self):
        """备份当前游戏标签页选中的 Mod 到仓库"""
        app = self.tree.winfo_toplevel()
        if hasattr(app, "_library_backup"):
            app._library_backup()

    def _notify(self, msg):
        if self.on_status:
            self.on_status(msg)


# ═══════════════════════════════════════════════════════════
# Nexus Mods API（应用中直接下载，无需跳转浏览器）
# ═══════════════════════════════════════════════════════════
class NexusError(Exception):
    """Nexus API 调用相关的错误"""
    pass


class NexusAPI:
    """Nexus Mods v1 API 封装（需用户免费的 API Key）"""
    BASE = "https://api.nexusmods.com/v1"
    GAME = "palworld"
    UA = "PalworldModManager/1.0 (tkinter)"
    # 限流：非会员 1 请求/秒；加锁保证 API 调用间隔
    _last_call = 0.0
    _rate_lock = threading.Lock()
    # 缓存 game 域名的数字 id（Nexus 用数字 id 而非域名做查询参数）
    _game_id_cache: int | None = None

    @classmethod
    def _rate_limit(cls):
        with cls._rate_lock:
            now = time.time()
            wait = 1.1 - (now - cls._last_call)
            if wait > 0:
                time.sleep(wait)
            cls._last_call = time.time()

    @classmethod
    def _headers(cls, api_key: str) -> dict:
        return {
            "apikey": api_key,
            "Accept": "application/json",
            "User-Agent": cls.UA,
        }

    @classmethod
    def _request(cls, path: str, api_key: str, params: dict | None = None):
        cls._rate_limit()
        url = cls.BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url, headers=cls._headers(api_key), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "ignore")
            except Exception:
                pass
            raise NexusError(cls._http_error_message(e.code, body))
        except urllib.error.URLError as e:
            raise NexusError(f"网络错误：{e.reason}")
        except Exception as e:
            raise NexusError(f"请求失败：{e}")

    @staticmethod
    def _http_error_message(code: int, body: str) -> str:
        if code in (401, 403):
            return "API Key 无效或无权限（请在 Nexus 账户 → API Access 生成 Key）"
        if code == 429:
            return "请求过于频繁，Nexus 正在限流，请稍候几秒再试"
        if code == 404:
            return "未找到该资源（Mod 或文件可能已失效/下架）"
        return f"Nexus 返回错误 {code}：{body[:200]}"

    @classmethod
    def validate_key(cls, api_key: str) -> dict:
        return cls._request("/users/validate", api_key)

    @classmethod
    def get_game_id(cls, api_key: str, force: bool = False) -> int:
        """获取 Palworld 的数字 game_id（自动缓存）。Nexus API 用数字 id 而非域名做查询参数。"""
        if cls._game_id_cache and not force:
            return cls._game_id_cache
        data = cls._request(f"/games/{cls.GAME}.json", api_key)
        gid = int(data.get("id") or data.get("game_id") or 0)
        if not gid:
            raise NexusError(f"无法从 Nexus 获取 {cls.GAME} 的 game_id：返回数据异常")
        cls._game_id_cache = gid
        return gid

    @classmethod
    def fetch_default_list(cls, api_key: str) -> list:
        """拉取默认 Mod 列表 = trending + latest_added + latest_updated，去重。
        共约 30 个，全是带完整信息的 Mod。这是进入下载标签时的默认展示。"""
        seen, out = set(), []
        for fn in (cls.fetch_trending, cls.fetch_latest_added, cls.fetch_latest_updated):
            try:
                for m in fn(api_key):
                    mid = m.get("mod_id")
                    if mid and mid not in seen:
                        seen.add(mid)
                        out.append(m)
            except NexusError:
                # 单个端点失败不阻塞整体；继续下一个
                continue
        return out

    @classmethod
    def fetch_all_ids(cls, api_key: str, period: str = "1m") -> list:
        """拉取该游戏在指定时间窗口内更新过的所有 Mod 的 mod_id 列表。
        已知可用：period ∈ {"1d","1w","1m"}，分别返回约 162 / 564 / 620 条 id。
        返回的列表元素只有 mod_id / latest_file_update / latest_mod_activity，
        完整信息需再调 get_mod()。"""
        if period not in ("1d", "1w", "1m"):
            period = "1m"
        return cls._request(
            f"/games/{cls.GAME}/mods/updated.json", api_key,
            {"period": period})

    @classmethod
    def get_mod(cls, api_key: str, mod_id: int) -> dict:
        """拉取单个 Mod 的完整信息。"""
        return cls._request(f"/games/{cls.GAME}/mods/{mod_id}", api_key)

    @classmethod
    def fetch_trending(cls, api_key: str) -> list:
        """拉取该游戏当前热门 Mod（固定 10 条）。"""
        return cls._request(f"/games/{cls.GAME}/mods/trending.json", api_key)

    @classmethod
    def fetch_latest_added(cls, api_key: str) -> list:
        """拉取该游戏最新添加的 Mod（固定 10 条）。"""
        return cls._request(f"/games/{cls.GAME}/mods/latest_added.json", api_key)

    @classmethod
    def fetch_latest_updated(cls, api_key: str) -> list:
        """拉取该游戏最近更新的 Mod（固定 10 条）。"""
        return cls._request(f"/games/{cls.GAME}/mods/latest_updated.json", api_key)

    @classmethod
    def search(cls, api_key: str, terms: str, sort: str = "popular", page: int = 1):
        """兼容旧调用：直接返回默认 30 个 Mod。"""
        return cls.fetch_default_list(api_key)

    @classmethod
    def get_files(cls, api_key: str, mod_id: int) -> dict:
        return cls._request(f"/games/{cls.GAME}/mods/{mod_id}/files", api_key)

    @classmethod
    def get_download_url(cls, api_key: str, mod_id: int, file_id: int) -> list:
        return cls._request(
            f"/games/{cls.GAME}/mods/{mod_id}/files/{file_id}/download_link", api_key)

    @classmethod
    def download_file(cls, url: str, dest: str, progress_cb=None):
        req = urllib.request.Request(url, headers={
            "User-Agent": cls.UA,
            "Referer": "https://www.nexusmods.com/",
        })
        with urllib.request.urlopen(req, timeout=180) as resp:
            total = int(resp.headers.get("Content-Length", "0") or "0")
            downloaded = 0
            with open(dest, "wb") as f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)
        return dest


class DownloadTabPanel:
    """Nexus Mods 下载标签页：搜索 / 浏览 / 一键下载（全程在应用内完成）"""
    SORT_MAP = {"热门": "popular", "最新": "newest",
                "最高评分": "top", "最近更新": "updated"}

    def __init__(self, parent, on_status=None):
        self._app = None
        self.root = None
        self.on_status = on_status
        self.search_results = []
        self._all_mods_cache = []  # 最近一次拉取的完整 Mod 列表（用于本地过滤）
        self.current_mod = None
        self.current_files = []
        self.selected_file = None
        self.downloading = False
        self._loading_all = False  # 后台「加载全部」进行中标记
        self._load_all_cancel = False  # 后台加载取消标记

        frame = ttk.Frame(parent)
        self.frame = frame

        # ── API Key 状态栏 ──
        topbar = ttk.Frame(frame)
        topbar.pack(fill="x", pady=(0, 6))
        self.key_status_var = tk.StringVar(value="⚠️ 未配置 Nexus API Key")
        ttk.Label(topbar, textvariable=self.key_status_var,
                  style="Muted.TLabel").pack(side="left")
        ttk.Button(topbar, text="❓ 如何获取", command=self._show_api_help
                   ).pack(side="right", padx=4)
        ttk.Button(topbar, text="🔑 设置/修改 Key", command=self._set_api_key,
                   style="Accent.TButton").pack(side="right")

        # ── 搜索栏 ──
        sbar = ttk.Frame(frame)
        sbar.pack(fill="x", pady=(0, 6))
        ttk.Label(sbar, text="🔍").pack(side="left", padx=(0, 4))
        self.search_var = tk.StringVar()
        entry = ttk.Entry(sbar, textvariable=self.search_var)
        entry.pack(side="left", fill="x", expand=True, padx=4)
        entry.bind("<Return>", lambda e: self._do_search())
        # 实时本地过滤：边输入边过滤（不重新拉取）
        self.search_var.trace_add("write", lambda *_: self._local_filter())
        self.sort_var = tk.StringVar(value="热门")
        sort_cb = ttk.Combobox(sbar, textvariable=self.sort_var, width=11,
                               state="readonly", values=list(self.SORT_MAP.keys()))
        sort_cb.pack(side="left", padx=4)
        # 切换排序时只本地重排，不重新拉取
        self.sort_var.trace_add("write", lambda *_: self._local_filter())
        ttk.Button(sbar, text="搜索", command=self._do_search,
                   style="Accent.TButton").pack(side="left")
        # 加载更多按钮：后台拉取最近一月约 620 个 Mod 完整信息
        self.load_all_btn = ttk.Button(sbar, text="📋 加载全部 (~620)",
                                       command=self._start_load_all)
        self.load_all_btn.pack(side="left", padx=(4, 0))

        # ── 主体：左右分栏 ──
        paned = ttk.PanedWindow(frame, orient="horizontal")
        paned.pack(fill="both", expand=True)

        # 左侧：搜索结果
        left = ttk.Frame(paned)
        cols = ("name", "author", "version", "downloads", "endorse")
        self.res_tree = ttk.Treeview(left, columns=cols, show="headings",
                                     selectmode="browse")
        self.res_tree.heading("name", text="名称")
        self.res_tree.heading("author", text="作者")
        self.res_tree.heading("version", text="版本")
        self.res_tree.heading("downloads", text="下载量")
        self.res_tree.heading("endorse", text="推荐")
        self.res_tree.column("name", width=210)
        self.res_tree.column("author", width=90)
        self.res_tree.column("version", width=70)
        self.res_tree.column("downloads", width=75, anchor="center")
        self.res_tree.column("endorse", width=60, anchor="center")
        rsb = ttk.Scrollbar(left, orient="vertical", command=self.res_tree.yview)
        self.res_tree.configure(yscrollcommand=rsb.set)
        self.res_tree.pack(side="left", fill="both", expand=True)
        rsb.pack(side="right", fill="y")
        self.res_tree.bind("<<TreeviewSelect>>", self._on_result_select)
        paned.add(left, weight=3)

        # 右侧：详情 + 文件 + 下载
        right = ttk.Frame(paned)
        paned.add(right, weight=2)

        self.mod_name_var = tk.StringVar(value="— 未选择 Mod —")
        ttk.Label(right, textvariable=self.mod_name_var,
                  style="Heading.TLabel").pack(anchor="w", pady=(2, 2))
        self.mod_info_var = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.mod_info_var,
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 4))

        sum_frame = ttk.Frame(right)
        sum_frame.pack(fill="x", pady=(0, 6))
        self.summary_text = tk.Text(sum_frame, height=4, wrap="word",
                                    bg=Theme.ENTRY_BG, fg=Theme.FG,
                                    font=("Microsoft YaHei UI", 9),
                                    relief="flat", state="disabled")
        self.summary_text.pack(fill="x")

        ttk.Label(right, text="📂 可选文件（双击或选中后下载）",
                  style="Muted.TLabel").pack(anchor="w", pady=(2, 2))
        fcols = ("fname", "fver", "fsize")
        self.file_tree = ttk.Treeview(right, columns=fcols, show="headings",
                                      selectmode="browse", height=6)
        self.file_tree.heading("fname", text="文件名")
        self.file_tree.heading("fver", text="版本")
        self.file_tree.heading("fsize", text="大小")
        self.file_tree.column("fname", width=210)
        self.file_tree.column("fver", width=60)
        self.file_tree.column("fsize", width=75, anchor="center")
        fsb = ttk.Scrollbar(right, orient="vertical", command=self.file_tree.yview)
        self.file_tree.configure(yscrollcommand=fsb.set)
        self.file_tree.pack(side="left", fill="both", expand=True)
        fsb.pack(side="right", fill="y")
        self.file_tree.bind("<<TreeviewSelect>>", self._on_file_select)
        self.file_tree.bind("<Double-1>", self._on_file_double)

        # 下载按钮 + 进度
        dl_frame = ttk.Frame(right)
        dl_frame.pack(fill="x", pady=(6, 2))
        self.download_btn = ttk.Button(dl_frame, text="⬇️ 下载所选文件",
                                       command=self._on_download_click,
                                       style="Accent.TButton", state="disabled")
        self.download_btn.pack(fill="x")

        self.progress = ttk.Progressbar(right, orient="horizontal",
                                        mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(4, 0))
        self.progress_label = tk.StringVar(value="")
        ttk.Label(right, textvariable=self.progress_label,
                  style="Muted.TLabel").pack(anchor="w")

    # ── 基础辅助 ──
    def _get_key(self) -> str:
        if self._app:
            return self._app.settings.get("nexus_api_key", "").strip()
        return ""

    def _ui(self, fn, *args):
        """在主线程安全地调度 UI 更新"""
        if self.root:
            self.root.after(0, fn, *args)
        elif self._app:
            self._app.root.after(0, fn, *args)

    def _set_status(self, msg: str):
        if self.on_status:
            self.on_status(msg)

    def refresh(self):
        key = self._get_key()
        if key:
            self.key_status_var.set("✅ 已配置 Nexus API Key")
        else:
            self.key_status_var.set("⚠️ 未配置 Nexus API Key（下载前需先设置）")

    # ── API Key 管理 ──
    def _set_api_key(self):
        if not self._app:
            return
        old = self._get_key()
        new = simpledialog.askstring(
            "Nexus API Key",
            "粘贴你的 Nexus Mods API Key\n（免费获取：Nexus 账户 → API Access）",
            initialvalue=old, parent=self.frame)
        if new is None:
            return
        new = new.strip()
        if not new:
            self._app.settings["nexus_api_key"] = ""
            Settings.save(self._app.settings)
            self.refresh()
            return
        try:
            user = NexusAPI.validate_key(new)
            name = user.get("name", "?")
            prem = "是" if user.get("is_premium") else "否"
            self._app.settings["nexus_api_key"] = new
            Settings.save(self._app.settings)
            self.refresh()
            messagebox.showinfo("验证成功",
                                f"API Key 有效\n用户：{name}\n会员：{prem}")
            # 验证成功后自动加载 Palworld Mod 列表（用户当前就在下载标签）
            self._auto_loaded = False
            self.auto_load_if_ready()
        except NexusError as e:
            messagebox.showerror("验证失败", str(e))

    def _show_api_help(self):
        url = "https://www.nexusmods.com/users/myaccount?tab=api%20access"
        dlg = tk.Toplevel(self.frame)
        dlg.title("如何获取 Nexus API Key")
        dlg.configure(bg=Theme.BG)
        dlg.transient(self.frame)
        dlg.grab_set()
        dlg.resizable(False, False)
        ttk.Label(dlg, text="获取免费 API Key 步骤：",
                  style="Heading.TLabel", background=Theme.BG
                  ).pack(padx=20, pady=(15, 8))
        steps = ("1. 登录 Nexus Mods 网站（nexusmods.com）\n"
                 "2. 右上角头像 → Account → API Access\n"
                 "3. 生成 Personal API Key（完全免费）\n"
                 "4. 复制并粘贴到本工具的「设置/修改 Key」")
        ttk.Label(dlg, text=steps, background=Theme.BG, justify="left",
                  font=("Microsoft YaHei UI", 10)).pack(padx=20, pady=(0, 10))
        row = ttk.Frame(dlg)
        row.pack(pady=(0, 12))
        url_var = tk.StringVar(value=url)
        e = ttk.Entry(row, textvariable=url_var, width=46, state="readonly")
        e.pack(side="left", padx=5)
        ttk.Button(row, text="复制链接",
                   command=lambda: self._copy(url)).pack(side="left", padx=2)
        ttk.Button(row, text="打开网页",
                   command=lambda: webbrowser.open(url)).pack(side="left", padx=2)
        center_window(dlg, 470, 250)
        dlg.wait_window()

    def _copy(self, text):
        try:
            self.frame.clipboard_clear()
            self.frame.clipboard_append(text)
        except Exception:
            pass

    # ── 搜索 ──
    def _do_search(self, silent: bool = False):
        if self.downloading or self._loading_all:
            return
        key = self._get_key()
        if not key:
            if not silent:
                messagebox.showwarning("需要 API Key",
                                       "请先点击右上角「🔑 设置/修改 Key」配置 Nexus API Key")
            return
        self.res_tree.delete(*self.res_tree.get_children())
        self.search_results = []
        self._all_mods_cache = []
        self.download_btn.configure(state="disabled")
        self._set_status("正在拉取 Palworld 热门 Mod…")
        threading.Thread(target=self._search_thread, args=(key, silent),
                         daemon=True).start()

    def auto_load_if_ready(self):
        """切换到下载标签时调用：有 API Key 且未加载过则自动拉取默认 Mod 列表"""
        if getattr(self, "_auto_loaded", False):
            return
        if self.downloading or self._loading_all:
            return
        if not self._get_key():
            return  # 没有 Key 时静默，不弹窗（用户首次进标签时引导其设置）
        self._auto_loaded = True
        try:
            self.sort_var.set("热门")
        except Exception:
            pass
        self._do_search(silent=True)

    def _search_thread(self, key, silent=False):
        # 默认拉取 trending + latest_added + latest_updated（去重后约 30 条完整信息 Mod）
        try:
            mods = NexusAPI.fetch_default_list(key)
        except NexusError as e:
            if silent:
                self._ui(self._search_silent_fail, str(e))
            else:
                self._ui(self._search_error, str(e))
            return
        if not isinstance(mods, list):
            mods = []
        self._ui(self._search_done, mods,
                 self.search_var.get().strip(),
                 self.SORT_MAP.get(self.sort_var.get(), "popular"),
                 silent)

    def _search_silent_fail(self, msg):
        self._auto_loaded = False  # 允许下次重试
        self._set_status("自动加载失败：" + msg)

    def _search_error(self, msg):
        self._set_status("搜索失败：" + msg)
        messagebox.showerror("搜索失败", msg)

    def _local_filter(self):
        """用缓存的 _all_mods_cache 重新做本地过滤 + 排序 + 渲染（不重新拉取网络）"""
        if not getattr(self, "_all_mods_cache", None):
            return
        self._search_done(
            self._all_mods_cache,
            terms=self.search_var.get().strip(),
            sort=self.SORT_MAP.get(self.sort_var.get(), "popular"),
            silent=True)

    def _start_load_all(self):
        """点击「加载全部 ~620」按钮：后台拉取最近一月所有 Mod 的完整信息"""
        if self._loading_all or self.downloading:
            return
        key = self._get_key()
        if not key:
            messagebox.showwarning("需要 API Key",
                                   "请先配置 Nexus API Key")
            return
        if not messagebox.askyesno("加载全部 Mod",
                                   "将从 Nexus 拉取最近一月约 620 个 Mod 的完整信息\n"
                                   "受 Nexus 限流（1 请求/秒），预计耗时 10–15 分钟。\n\n"
                                   "是否继续？"):
            return
        self._loading_all = True
        self._load_all_cancel = False
        # 切换按钮为「取消」
        self.load_all_btn.configure(text="⏹ 取消加载", command=self._cancel_load_all)
        self._set_status("开始加载全部 Mod（后台进行中）…")
        threading.Thread(target=self._load_all_thread, args=(key,), daemon=True).start()

    def _cancel_load_all(self):
        self._load_all_cancel = True
        self.load_all_btn.configure(text="📋 加载全部 (~620)", command=self._start_load_all)
        self._set_status("已请求取消加载…")

    def _load_all_thread(self, key):
        try:
            ids = NexusAPI.fetch_all_ids(key, period="1m")
        except NexusError as e:
            self._ui(self._load_all_done, None, f"获取 Mod 列表失败：{e}")
            return
        total = len(ids)
        if total == 0:
            self._ui(self._load_all_done, [], "没有可加载的 Mod")
            return
        # 合并到现有缓存（去重），按需逐个拉取完整信息
        existing = {m.get("mod_id"): m for m in self._all_mods_cache}
        new_mods = []
        for i, item in enumerate(ids):
            if self._load_all_cancel:
                self._ui(self._load_all_done, new_mods, "已取消")
                return
            mid = item.get("mod_id")
            if not mid or mid in existing:
                continue
            try:
                detail = NexusAPI.get_mod(key, mid)
                # 用完整详情替换简化版
                if isinstance(detail, dict):
                    new_mods.append(detail)
            except NexusError:
                continue  # 单个失败跳过
            # 进度反馈（每 10 个或最后一个）
            if (i + 1) % 10 == 0 or i + 1 == total:
                pct = int((i + 1) * 100 / total)
                self._ui(self._load_all_progress, i + 1, total, pct, list(new_mods))
        self._ui(self._load_all_done, new_mods, f"加载完成 {len(new_mods)} 个新 Mod")

    def _load_all_progress(self, done, total, pct, new_mods):
        # 合并新加载的到缓存
        existing_ids = {m.get("mod_id") for m in self._all_mods_cache}
        for m in new_mods:
            if m.get("mod_id") not in existing_ids:
                self._all_mods_cache.append(m)
        # 重新渲染
        self._local_filter()
        self._set_status(f"加载全部：{done}/{total} ({pct}%)")

    def _load_all_done(self, new_mods, msg):
        self._loading_all = False
        self.load_all_btn.configure(text="📋 加载全部 (~620)", command=self._start_load_all)
        if new_mods is None:
            self._set_status(msg)
            messagebox.showerror("加载失败", msg)
            return
        # 最终合并
        if new_mods:
            existing_ids = {m.get("mod_id") for m in self._all_mods_cache}
            added = 0
            for m in new_mods:
                if m.get("mod_id") not in existing_ids:
                    self._all_mods_cache.append(m)
                    added += 1
            self._local_filter()
            self._set_status(f"✅ {msg} · 缓存共 {len(self._all_mods_cache)} 个 Mod")
        else:
            self._set_status(msg)
            if "取消" not in msg and "失败" not in msg:
                messagebox.showinfo("加载完成", msg)

    def _search_done(self, mods, terms="", sort="popular", silent=False):
        """本地排序 + 关键词过滤，再渲染到列表。"""
        if not isinstance(mods, list):
            mods = []
        # 注意：mods 是「增量」时（_load_all_progress 调用），不替换缓存；
        # 仅当 mods 是完整集合时（_search_thread 调用）才覆盖缓存。
        if mods and len(mods) > 0 and not getattr(self, "_all_mods_cache", None):
            self._all_mods_cache = list(mods)
        elif mods and len(mods) >= len(getattr(self, "_all_mods_cache", [])):
            # _search_thread / _local_filter 调来的完整集（>= 当前缓存大小才覆盖）
            self._all_mods_cache = list(mods)
        # 本地排序
        def _k(m):
            if sort == "newest":
                return m.get("created_timestamp") or 0
            if sort == "updated":
                return m.get("updated_timestamp") or 0
            if sort == "top":
                return m.get("endorsement_count") or 0
            # popular / 默认：综合 = downloads*1 + endorsement*10
            dl = m.get("mod_downloads") or m.get("downloads") or 0
            ed = m.get("endorsement_count") or m.get("endorsement") or 0
            return dl + ed * 10
        sorted_mods = sorted(self._all_mods_cache, key=_k, reverse=True)
        # 本地关键词过滤（匹配 name / summary / author）
        if terms:
            t = terms.lower()
            sorted_mods = [m for m in sorted_mods if
                           t in str(m.get("name", "")).lower()
                           or t in str(m.get("summary", "")).lower()
                           or t in str(m.get("author", "")).lower()]
        self.search_results = sorted_mods
        self.res_tree.delete(*self.res_tree.get_children())
        for i, m in enumerate(sorted_mods):
            name = str(m.get("name", ""))
            author = str(m.get("author", ""))
            version = str(m.get("version", "") or "")
            dl = m.get("mod_downloads") or m.get("downloads") or 0
            ed = m.get("endorsement_count") or m.get("endorsement") or 0
            self.res_tree.insert("", "end", iid=str(i), values=(
                name, author, version, f"{dl:,}", f"{ed:,}"))
        total = len(self._all_mods_cache)
        shown = len(sorted_mods)
        if terms and shown != total:
            self._set_status(f"已加载 {total} 个 Mod · 显示 {shown} 个（按关键词「{terms}」过滤）")
        else:
            self._set_status(f"已加载 Palworld Mod {total} 个（热门/最新/最近更新合并去重）")
        if not sorted_mods and not silent and total > 0:
            if terms:
                messagebox.showinfo("无结果", f"在 {total} 个 Mod 中未匹配到「{terms}」")
            else:
                messagebox.showinfo("无结果", "未找到相关 Mod")

    # ── 选择 Mod → 加载文件 ──
    def _on_result_select(self, event):
        sel = self.res_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx >= len(self.search_results):
            return
        mod = self.search_results[idx]
        self.current_mod = mod
        self._show_mod_detail(mod)
        self.file_tree.delete(*self.file_tree.get_children())
        self.current_files = []
        self.selected_file = None
        self.download_btn.configure(state="disabled")
        self._set_status(f"正在加载文件列表：{mod.get('name', '')}")
        threading.Thread(target=self._files_thread,
                         args=(mod.get("mod_id"),), daemon=True).start()

    def _show_mod_detail(self, mod):
        self.mod_name_var.set(str(mod.get("name", ""))[:60])
        author = str(mod.get("author", ""))
        version = str(mod.get("version", "") or "")
        downloads = mod.get("downloads", 0) or 0
        updated = mod.get("updated_timestamp", 0) or 0
        info = f"作者：{author}  |  版本：{version}  |  下载：{downloads:,}"
        if updated:
            try:
                dt = datetime.datetime.fromtimestamp(updated).strftime("%Y-%m-%d")
                info += f"  |  更新：{dt}"
            except Exception:
                pass
        self.mod_info_var.set(info)
        summary = str(mod.get("summary", "") or "").strip()
        self.summary_text.configure(state="normal")
        self.summary_text.delete("1.0", "end")
        self.summary_text.insert("1.0", summary)
        self.summary_text.configure(state="disabled")

    def _files_thread(self, mod_id):
        key = self._get_key()
        try:
            data = NexusAPI.get_files(key, mod_id)
        except NexusError as e:
            self._ui(self._files_error, str(e))
            return
        files = data.get("files", []) if isinstance(data, dict) else []
        files = [f for f in files
                 if f.get("status", "ok") in ("ok", "published", "", None)]
        files.sort(key=lambda f: f.get("uploaded_timestamp", 0) or 0, reverse=True)
        self._ui(self._files_done, files)

    def _files_error(self, msg):
        self._set_status("文件列表加载失败：" + msg)
        messagebox.showerror("加载失败", msg)

    def _files_done(self, files):
        self.current_files = files
        self.file_tree.delete(*self.file_tree.get_children())
        for i, f in enumerate(files):
            fname = str(f.get("name", ""))
            fver = str(f.get("version", "") or "")
            size_kb = f.get("size_kb", 0) or 0
            size = format_size(size_kb * 1024) if size_kb else "未知"
            self.file_tree.insert("", "end", iid=str(i),
                                  values=(fname, fver, size))
        self._set_status(f"该 Mod 共有 {len(files)} 个文件")

    # ── 选择文件 ──
    def _on_file_select(self, event):
        sel = self.file_tree.selection()
        if not sel:
            self.selected_file = None
            self.download_btn.configure(state="disabled")
            return
        idx = int(sel[0])
        if idx >= len(self.current_files):
            return
        self.selected_file = self.current_files[idx]
        if not self.downloading:
            self.download_btn.configure(state="normal")

    def _on_file_double(self, event):
        self._on_file_select(event)
        if self.selected_file and not self.downloading:
            self._start_download()

    def _on_download_click(self):
        if self.selected_file and not self.downloading:
            self._start_download()

    # ── 下载流程 ──
    def _start_download(self):
        if not self.current_mod or not self.selected_file or self.downloading:
            return
        key = self._get_key()
        if not key:
            messagebox.showwarning("需要 API Key", "请先配置 Nexus API Key")
            return
        mod_id = self.current_mod.get("mod_id")
        file_id = self.selected_file.get("file_id")
        orig_name = str(self.selected_file.get("name", "")) or f"{mod_id}_{file_id}"
        safe = re.sub(r'[\\/:*?"<>|]', "_", orig_name)
        if not safe.lower().endswith((".zip", ".7z", ".rar", ".pak",
                                       ".lua", ".dll", ".json", ".jsonc")):
            safe += ".zip"

        dl_dir = os.path.join(ModLibrary._base_dir(), ".downloads")
        os.makedirs(dl_dir, exist_ok=True)
        dest = os.path.join(dl_dir, safe)
        base, ext = os.path.splitext(dest)
        n = 1
        while os.path.exists(dest):
            dest = f"{base}_{n}{ext}"
            n += 1

        mod_name = str(self.current_mod.get("name", ""))
        self.downloading = True
        self.download_btn.configure(state="disabled")
        self.progress["value"] = 0
        self.progress_label.set(f"正在获取下载链接：{safe}")
        self._set_status(f"开始下载：{mod_name}")
        threading.Thread(target=self._download_thread,
                         args=(key, mod_id, file_id, dest, mod_name, safe),
                         daemon=True).start()

    def _download_thread(self, key, mod_id, file_id, dest, mod_name, safe):
        try:
            links = NexusAPI.get_download_url(key, mod_id, file_id)
            if not isinstance(links, list) or not links:
                raise NexusError("未获取到下载链接")
            uri = None
            for ln in links:
                u = ln.get("URI") or ln.get("uri")
                if u:
                    uri = u
                    break
            if not uri:
                raise NexusError("下载链接为空（该文件可能需要 Nexus 会员）")
            self._ui(self.progress_label.set, f"正在下载：{safe}")
            NexusAPI.download_file(
                uri, dest,
                progress_cb=lambda d, t: self._ui(self._on_progress, d, t))
            self._ui(self._on_download_done, dest, mod_id, mod_name, safe)
        except NexusError as e:
            self._ui(self._on_download_error, str(e))
        except Exception as e:
            self._ui(self._on_download_error, f"下载异常：{e}")

    def _on_progress(self, downloaded, total):
        if total:
            self.progress["value"] = min(100, downloaded / total * 100)
        self.progress_label.set(
            f"{format_size(downloaded)} / {format_size(total) if total else '未知大小'}")

    def _on_download_error(self, msg):
        self.downloading = False
        self.download_btn.configure(
            state="normal" if self.selected_file else "disabled")
        self.progress["value"] = 0
        self.progress_label.set("下载失败")
        self._set_status("下载失败：" + msg)
        messagebox.showerror("下载失败", msg)

    def _on_download_done(self, dest, mod_id, mod_name, safe):
        self.downloading = False
        self.progress["value"] = 100
        self.progress_label.set(f"下载完成：{safe}")
        self._set_status(f"下载完成：{mod_name}")

        # 自动检测类型并加入仓库
        detected = ModManager.detect_mod_type(dest)
        if detected not in ModLibrary.TYPE_DIRS:
            detected = "paks_mods"
        lib_name = ModLibrary.add(dest, detected)
        try:
            os.remove(dest)
        except OSError:
            pass

        if not lib_name:
            messagebox.showwarning("加入仓库失败",
                                   "该文件可能已存在于仓库中（同名）")
            self.download_btn.configure(
                state="normal" if self.selected_file else "disabled")
            return

        # 写入来源备注与更新时间
        note = f"来源：Nexus Mods\nhttps://www.nexusmods.com/palworld/mods/{mod_id}"
        NotesManager.set("_library_", lib_name, note)
        NotesManager.set_time("_library_", lib_name,
                              datetime.datetime.now().strftime("%Y-%m-%d"))
        if self._app and hasattr(self._app, "library_panel"):
            self._app.library_panel.refresh()

        type_labels = {"paks_mods": "~mods (PAK)",
                       "ue4ss_mods": "UE4SS Mods",
                       "palschema": "PalSchema"}
        ans = messagebox.askyesno(
            "下载完成",
            f"已下载并加入仓库：\n{lib_name}\n"
            f"自动识别类型：{type_labels.get(detected, detected)}\n\n"
            f"是否立即安装到游戏？")
        self.download_btn.configure(
            state="normal" if self.selected_file else "disabled")
        if ans and self._app:
            self._app._library_install_to_target(
                self._app.library_panel, lib_name, detected)


class PalworldModManager:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("幻兽帕鲁 Mod 管理器")
        self.settings = Settings.load()

        self.mod_dirs = {
            "paks_mods":  {"label": "~mods (.pak)",  "hint": "Pal/Content/Paks/~mods"},
            "ue4ss_mods": {"label": "UE4SS Mods",    "hint": "Pal/Binaries/Win64/ue4ss/Mods"},
            "palschema":  {"label": "PalSchema",     "hint": "Pal/Binaries/Win64/ue4ss/Mods/PalSchema/mods"},
        }
        saved_dirs = self.settings.get("mod_dirs", {})
        for k in self.mod_dirs:
            self.mod_dirs[k]["path"] = saved_dirs.get(k, "")

        self.game_root = self.settings.get("game_root", "")
        self.hide_system_var = tk.BooleanVar(
            value=self.settings.get("ue4ss_hide_system", True))

        self._setup_theme()
        self._build_ui()

        geom = self.settings.get("window_geometry", "1100x700")
        try:
            w, h = geom.split("x")
            center_window(self.root, int(w), int(h))
        except Exception:
            center_window(self.root, 1100, 700)
        self.root.minsize(1000, 600)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # 让子面板可通过 root 找到主窗口（用于跨面板回调）
        self.root._app = self

        if any(self.mod_dirs[k]["path"] for k in self.mod_dirs):
            self.root.after(200, self._sync_all_notes)
            self.root.after(400, self._refresh_all)

    def _setup_theme(self):
        style = ttk.Style()
        style.theme_use("clam")

        style.configure(".", background=Theme.BG, foreground=Theme.FG,
                       fieldbackground=Theme.ENTRY_BG, borderwidth=0)
        style.configure("TFrame", background=Theme.BG)
        style.configure("Card.TFrame", background=Theme.BG_SECONDARY, relief="flat")
        style.configure("TLabel", background=Theme.BG, foreground=Theme.FG)
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 16, "bold"),
                       foreground=Theme.ACCENT, background=Theme.BG)
        style.configure("Heading.TLabel", font=("Microsoft YaHei UI", 11, "bold"),
                       foreground=Theme.FG, background=Theme.BG)
        style.configure("Muted.TLabel", font=("Microsoft YaHei UI", 9),
                       foreground=Theme.FG_MUTED, background=Theme.BG)

        style.configure("TButton", background=Theme.BUTTON_BG, foreground=Theme.FG,
                       borderwidth=0, font=("Microsoft YaHei UI", 9))
        style.map("TButton",
                  background=[("active", Theme.BUTTON_ACTIVE),
                             ("!disabled", Theme.BUTTON_BG)],
                  foreground=[("disabled", Theme.FG_MUTED)])

        style.configure("Accent.TButton", background=Theme.ACCENT,
                       foreground=Theme.BG, font=("Microsoft YaHei UI", 9, "bold"))
        style.map("Accent.TButton",
                  background=[("active", Theme.ACCENT_HOVER), ("!disabled", Theme.ACCENT)])

        style.configure("Danger.TButton", background=Theme.RED, foreground=Theme.BG)
        style.map("Danger.TButton", background=[("active", "#ff5c8a"), ("!disabled", Theme.RED)])

        style.configure("TEntry", fieldbackground=Theme.ENTRY_BG, foreground=Theme.FG,
                       borderwidth=0, insertcolor=Theme.FG)

        style.configure("TCheckbutton", background=Theme.BG, foreground=Theme.FG)
        style.map("TCheckbutton",
                  background=[("active", Theme.BG), ("selected", Theme.BG)])

        style.configure("TProgressbar", background=Theme.PROGRESS_FILL,
                       troughcolor=Theme.PROGRESS_BG, borderwidth=0)

        style.configure("Treeview", background=Theme.BG_SECONDARY,
                       foreground=Theme.FG, fieldbackground=Theme.BG_SECONDARY,
                       borderwidth=0, rowheight=28)
        style.configure("Treeview.Heading", background=Theme.BG_TERTIARY,
                       foreground=Theme.FG, font=("Microsoft YaHei UI", 9, "bold"),
                       borderwidth=0)
        style.map("Treeview", background=[("selected", Theme.BG_TERTIARY)],
                 foreground=[("selected", Theme.ACCENT)])

        style.configure("TScrollbar", background=Theme.BG_TERTIARY,
                       troughcolor=Theme.BG, borderwidth=0, arrowsize=14)
        style.map("TScrollbar", background=[("active", Theme.BUTTON_ACTIVE)])

        style.configure("TNotebook", background=Theme.BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=Theme.TAB_BG, foreground=Theme.FG,
                       padding=(18, 6), font=("Microsoft YaHei UI", 9),
                       borderwidth=0)
        style.map("TNotebook.Tab",
                  background=[("selected", Theme.BG), ("active", Theme.BG_TERTIARY)],
                  foreground=[("selected", Theme.ACCENT)])

        self.root.configure(bg=Theme.BG)

    def _build_ui(self):
        header = ttk.Frame(self.root)
        header.pack(fill="x", padx=20, pady=(15, 5))
        ttk.Label(header, text="🎮 幻兽帕鲁 Mod 管理器",
                 style="Title.TLabel").pack(side="left")

        path_row = ttk.Frame(self.root)
        path_row.pack(fill="x", padx=20, pady=(5, 10))
        ttk.Label(path_row, text="游戏根目录：", style="Heading.TLabel").pack(side="left")
        self.game_root_var = tk.StringVar(value=self.game_root)
        ttk.Entry(path_row, textvariable=self.game_root_var).pack(
            side="left", fill="x", expand=True, padx=(8, 5))
        ttk.Button(path_row, text="浏览", command=self._browse_root).pack(side="left", padx=2)
        ttk.Button(path_row, text="自动检测", command=self._auto_detect
                  ).pack(side="left", padx=2)
        ttk.Button(path_row, text="手动选择路径", command=self._manual_select_paths
                  ).pack(side="left", padx=2)
        ttk.Button(path_row, text="全部刷新", command=self._refresh_all
                  ).pack(side="left", padx=2)

        main = ttk.PanedWindow(self.root, orient="horizontal")
        main.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        left = ttk.Frame(main)
        main.add(left, weight=3)
        right = ttk.Frame(main)
        main.add(right, weight=1)

        self._build_left(left)
        self._build_right(right)
        self._on_tab_changed()

        status_frame = ttk.Frame(self.root)
        status_frame.pack(fill="x", padx=20, pady=(0, 5))
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(status_frame, textvariable=self.status_var,
                 style="Muted.TLabel").pack(side="left")
        self.progress_var = tk.DoubleVar(value=0)
        self.progress_bar = ttk.Progressbar(status_frame, variable=self.progress_var,
                                            maximum=100, length=180)
        self.progress_bar.pack(side="right", padx=(10, 0))
        self.progress_label = ttk.Label(status_frame, text="", style="Muted.TLabel")
        self.progress_label.pack(side="right")

    def _build_left(self, parent):
        top_ops = ttk.Frame(parent)
        top_ops.pack(fill="x", pady=(0, 5))
        ttk.Button(top_ops, text="📦 安装 Mod (到当前标签页)",
                  command=self._install_to_active_tab,
                  style="Accent.TButton").pack(side="left")

        self.tab_path_var = tk.StringVar(value="")
        ttk.Label(top_ops, textvariable=self.tab_path_var,
                 style="Muted.TLabel").pack(side="right")

        self.notebook = ttk.Notebook(parent)
        self.notebook.pack(fill="both", expand=True)

        self.tabs = {}
        self.game_tab_order = ["paks_mods", "ue4ss_mods", "palschema"]

        # 游戏 Mod 目录 tabs
        for key in self.game_tab_order:
            cfg = self.mod_dirs[key]
            is_ue4ss = (key == "ue4ss_mods")
            exclude = PathDetector.UE4SS_SYSTEM_ITEMS if is_ue4ss else None
            hide_var = self.hide_system_var if is_ue4ss else None
            panel = ModTabPanel(self.notebook, tab_key=key,
                              label=cfg["label"], hint=cfg["hint"],
                              dir_path=cfg["path"],
                              on_status=self._set_status,
                              exclude=exclude,
                              hide_system_var=hide_var,
                              ue4ss_mode=is_ue4ss)
            panel._app = self
            self.notebook.add(panel.frame, text=f"  {cfg['label']}  ")
            self.tabs[key] = panel

        # Mod 仓库 tab（独立主标签）
        self.library_panel = LibraryTabPanel(self.notebook, on_status=self._set_status)
        self.library_panel._app = self
        self.notebook.add(self.library_panel.frame, text="  📦 Mod 仓库  ")
        self.library_tab_index = len(self.game_tab_order)

        # Mod 下载 tab（Nexus，应用内直接下载，无需跳转浏览器）
        self.download_panel = DownloadTabPanel(self.notebook, on_status=self._set_status)
        self.download_panel._app = self
        self.download_panel.root = self.root
        self.notebook.add(self.download_panel.frame, text="  ⬇️ 下载(Nexus)  ")
        self.download_tab_index = len(self.game_tab_order) + 1

        active = self.settings.get("active_tab", 0)
        max_idx = len(self.notebook.tabs()) - 1
        if 0 <= active <= max_idx:
            self.notebook.select(active)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    def _build_right(self, parent):
        # Nexus Mods 卡片（紧凑）
        card = ttk.Frame(parent, style="Card.TFrame")
        card.pack(fill="x", pady=(0, 10), ipady=5)

        ttk.Label(card, text="🌐 Nexus Mods",
                 font=("Microsoft YaHei UI", 11, "bold"),
                 foreground=Theme.ACCENT, background=Theme.BG_SECONDARY
                 ).pack(pady=(8, 3))

        btn_row = ttk.Frame(card)
        btn_row.pack(pady=(0, 8))
        btn_row.columnconfigure(0, weight=1)
        btn_row.columnconfigure(1, weight=1)
        ttk.Button(btn_row, text="Palworld Mods",
                  command=lambda: webbrowser.open(
                      "https://www.nexusmods.com/palworld"),
                  style="Accent.TButton").grid(row=0, column=0, padx=4, sticky="ew")
        ttk.Button(btn_row, text="UE4SS 分类",
                  command=lambda: webbrowser.open(
                      "https://www.nexusmods.com/palworld/mods/categories/23/")
                  ).grid(row=0, column=1, padx=4, sticky="ew")

        # ── 目录状态卡片 ──
        card2 = ttk.Frame(parent, style="Card.TFrame")
        card2.pack(fill="x", pady=(0, 5), ipady=10)

        ttk.Label(card2, text="📂 目录状态",
                 font=("Microsoft YaHei UI", 11, "bold"),
                 foreground=Theme.FG, background=Theme.BG_SECONDARY
                 ).pack(pady=(10, 5))

        self.dir_status_text = tk.StringVar(value="")
        ttk.Label(card2, textvariable=self.dir_status_text,
                 wraplength=220, justify="left", style="Muted.TLabel",
                 background=Theme.BG_SECONDARY
                 ).pack(padx=10, pady=(0, 10))

    def _get_active_tab_key(self) -> str | None:
        idx = self.notebook.index("current")
        keys = self.game_tab_order
        if 0 <= idx < len(keys):
            return keys[idx]
        return None

    def _get_active_panel(self) -> ModTabPanel | None:
        key = self._get_active_tab_key()
        return self.tabs.get(key) if key else None

    def _on_tab_changed(self, event=None):
        panel = self._get_active_panel()
        if panel:
            self.tab_path_var.set(
                f"📂 {panel.dir_path}" if panel.dir_path else "⚠️ 目录未设置，请先自动检测"
            )
        self._update_dir_status()
        # 进入「下载(Nexus)」标签时自动加载 Palworld Mod 列表
        try:
            cur = self.notebook.index(self.notebook.select())
            if cur == self.download_tab_index:
                self.download_panel.auto_load_if_ready()
        except Exception:
            pass

    def _update_dir_status(self):
        lines = []
        for key, cfg in self.mod_dirs.items():
            path = cfg["path"]
            if path and os.path.isdir(path):
                exclude = PathDetector.UE4SS_SYSTEM_ITEMS if (
                    key == "ue4ss_mods" and self.hide_system_var.get()
                ) else None
                if key == "ue4ss_mods":
                    s = ModManager.ue4ss_summary(path, exclude=exclude)
                else:
                    s = ModManager.summary(path, exclude=exclude)
                lines.append(f"✅ {cfg['label']}: {s['total']} 项 ({s['enabled']} 启用)")
            else:
                lines.append(f"❌ {cfg['label']}: 未找到")
        self.dir_status_text.set("\n".join(lines))

    def _set_status(self, msg: str):
        self.status_var.set(msg)

    def _resolve_mod_dirs(self, game_root: str) -> list[dict]:
        return PathDetector.detect_all_mod_dirs(game_root)

    def _browse_root(self):
        path = filedialog.askdirectory(title="选择 Palworld 游戏根目录")
        if path:
            path = os.path.normpath(path)
            self.game_root_var.set(path)
            self._apply_game_root(path)

    def _auto_detect(self):
        self.status_var.set("正在检测 Palworld 安装路径...")
        self.root.update_idletasks()
        root = PathDetector.detect_game_root()
        if root:
            self.game_root_var.set(root)
            self._apply_game_root(root)
            self.status_var.set(f"已检测到: {root}")
        else:
            messagebox.showwarning("未找到",
                                  "未能自动检测到 Palworld 安装路径。\n请手动浏览选择游戏根目录。")
            self.status_var.set("未找到游戏路径")

    def _manual_select_paths(self):
        """手动设置每个 Mod 目录的路径"""
        dlg = tk.Toplevel(self.root)
        dlg.title("手动选择 Mod 目录")
        dlg.configure(bg=Theme.BG)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)

        ttk.Label(dlg, text="手动选择 Mod 目录",
                 style="Heading.TLabel", background=Theme.BG
                 ).pack(padx=20, pady=(15, 5))
        ttk.Label(dlg, text="可以为每个 Mod 类型单独浏览选择目录路径：",
                 style="Muted.TLabel", background=Theme.BG
                 ).pack(padx=20, pady=(0, 10))

        path_vars = {}
        for key, cfg in self.mod_dirs.items():
            row = ttk.Frame(dlg)
            row.pack(fill="x", padx=20, pady=3)
            ttk.Label(row, text=cfg["label"], width=15,
                     style="Heading.TLabel", background=Theme.BG).pack(side="left")
            path_vars[key] = tk.StringVar(value=cfg["path"])
            entry = ttk.Entry(row, textvariable=path_vars[key], width=50)
            entry.pack(side="left", padx=5, fill="x", expand=True)

            def browse(k=key, var=path_vars[key]):
                p = filedialog.askdirectory(title=f"选择 {self.mod_dirs[k]['label']} 目录")
                if p:
                    var.set(os.path.normpath(p))

            ttk.Button(row, text="浏览",
                      command=browse).pack(side="left")

        # 按钮
        btn_frame = ttk.Frame(dlg)
        btn_frame.pack(pady=(15, 12))

        def apply():
            for key, var in path_vars.items():
                path = var.get().strip()
                if path and os.path.isdir(path):
                    self.mod_dirs[key]["path"] = path
                    self.settings["mod_dirs"][key] = path
                    if key in self.tabs:
                        self.tabs[key].set_dir(path)
            Settings.save(self.settings)
            self._update_dir_status()
            dlg.destroy()
            self.status_var.set("已更新 Mod 路径")

        ttk.Button(btn_frame, text="✅ 应用并刷新", command=apply,
                  style="Accent.TButton").pack(side="left", padx=5)
        ttk.Button(btn_frame, text="取消",
                  command=dlg.destroy).pack(side="left", padx=5)

        center_window(dlg, 620, 250)
        dlg.wait_window()

    def _apply_game_root(self, root: str):
        self.game_root = root
        self.settings["game_root"] = root
        found = self._resolve_mod_dirs(root)

        for item in found:
            key = item["key"]
            path = item["path"] if item["exists"] else ""
            self.mod_dirs[key]["path"] = path
            self.settings["mod_dirs"][key] = path
            if key in self.tabs:
                self.tabs[key].set_dir(path)

        Settings.save(self.settings)
        self._update_dir_status()

        missing = [item for item in found if not item["exists"]]
        if missing:
            names = ", ".join(item["label"] for item in missing)
            if messagebox.askyesno("目录缺失",
                                  f"以下 Mod 目录不存在:\n{names}\n\n是否自动创建？"):
                self._create_missing_dirs(root, found, missing)

    def _create_missing_dirs(self, game_root, all_found, missing):
        # 需要 spec 中的 subpath 来创建
        specs = {s["key"]: s["subpath"] for s in PathDetector.MOD_DIR_SPECS}
        for item in missing:
            key = item["key"]
            subpath = specs.get(key, "")
            if subpath:
                path = os.path.join(game_root, subpath)
                try:
                    os.makedirs(path, exist_ok=True)
                    self.mod_dirs[key]["path"] = path
                    self.settings["mod_dirs"][key] = path
                    if key in self.tabs:
                        self.tabs[key].set_dir(path)
                    self.status_var.set(f"已创建: {item['label']}")
                except OSError as e:
                    self.status_var.set(f"创建失败: {item['label']} - {e}")
        Settings.save(self.settings)

    def _refresh_all(self):
        for key, panel in self.tabs.items():
            panel.refresh()
        self.library_panel.refresh()
        self.download_panel.refresh()
        self._update_dir_status()
        self.status_var.set("已刷新全部")

    def _sync_all_notes(self):
        """启动时双向同步所有备注：游戏→仓库、仓库→游戏"""
        library_notes = NotesManager.get_all("_library_")
        for name, note in library_notes.items():
            if note:
                for gk in ["paks_mods", "ue4ss_mods", "palschema"]:
                    NotesManager.set(gk, name, note)
        for gk in ["paks_mods", "ue4ss_mods", "palschema"]:
            game_notes = NotesManager.get_all(gk)
            for name, note in game_notes.items():
                if note:
                    NotesManager.set("_library_", name, note)

    def _install_to_active_tab(self):
        panel = self._get_active_panel()
        if not panel or not panel.dir_path:
            messagebox.showwarning("未设置目录", "请先设置当前标签页的 Mod 目录")
            return

        files = filedialog.askopenfilenames(
            title="选择 Mod 文件/压缩包",
            filetypes=[
                ("所有 Mod 文件", "*.pak *.zip *.7z *.rar *.lua *.dll *.json"),
                ("PAK 文件", "*.pak"),
                ("ZIP 压缩包", "*.zip"),
                ("所有文件", "*.*"),
            ]
        )
        if not files:
            return

        installed = []
        failed = []
        install_fn = ModManager.ue4ss_install if panel.ue4ss_mode else ModManager.install
        for f in files:
            try:
                result = install_fn(panel.dir_path, f)
                if result:
                    if isinstance(result, list):
                        installed.extend(result)
                    else:
                        installed.append(result)
                else:
                    failed.append(os.path.basename(f))
            except Exception as e:
                failed.append(f"{os.path.basename(f)}: {e}")

        panel.refresh()
        self._update_dir_status()
        if installed:
            self.status_var.set(f"已安装 {len(installed)} 项")
        if failed:
            messagebox.showwarning("部分失败",
                                  "以下文件安装失败（可能已存在）：\n" + "\n".join(failed))

    # ── Mod 仓库操作 ──

    def _library_refresh(self):
        """刷新仓库列表"""
        tree = self.lib_tree
        tree.delete(*tree.get_children())
        items = ModLibrary.list()
        notes = NotesManager.get_all("_library_")
        for i, item in enumerate(items):
            note = notes.get(item["name"], "")
            tree.insert("", "end", iid=str(i),
                       values=(f"{item['modType']}  {item['name']}",
                               format_size(item["size"]),
                               note[:25] + "…" if len(note) > 25 else note))
        s = ModLibrary.summary()
        self.lib_count_var.set(f"共 {s['total']} 项，{format_size(s['totalSize'])}")

    def _library_selected(self) -> str | None:
        """获取仓库中选中的项名称"""
        sel = self.lib_tree.selection()
        if not sel:
            return None
        idx = int(sel[0])
        items = ModLibrary.list()
        if idx < len(items):
            return items[idx]["name"]
        return None

    def _library_refresh(self):
        """刷新仓库列表"""
        self.library_panel.refresh()

    def _library_add_files(self):
        """添加 Mod 文件到仓库"""
        files = filedialog.askopenfilenames(
            title="选择要添加到仓库的 Mod 文件",
            filetypes=[
                ("所有 Mod 文件", "*.pak *.zip *.7z *.rar *.lua *.dll *.json"),
                ("PAK 文件", "*.pak"),
                ("ZIP 压缩包", "*.zip"),
                ("所有文件", "*.*"),
            ]
        )
        if not files:
            return
        added = []
        failed = []
        for f in files:
            lib_key = ModManager.detect_mod_type(f)
            if lib_key not in ModLibrary.TYPE_DIRS:
                lib_key = "paks_mods"
            name = ModLibrary.add(f, lib_key)
            if name:
                added.append(name)
            else:
                failed.append(os.path.basename(f))
        self._library_refresh()
        if added:
            self.status_var.set(f"已添加到仓库: {len(added)} 项")
        if failed:
            messagebox.showwarning("部分失败",
                                  "以下文件添加失败（可能重名）：\n" + "\n".join(failed))

    def _library_add_folder(self):
        """添加 Mod 文件夹到仓库"""
        path = filedialog.askdirectory(title="选择要添加到仓库的 Mod 文件夹")
        if not path:
            return
        lib_key = ModManager.detect_mod_type(path)
        if lib_key not in ModLibrary.TYPE_DIRS:
            lib_key = "paks_mods"
        name = ModLibrary.add(path, lib_key)
        self._library_refresh()
        if name:
            self.status_var.set(f"已添加到仓库: {name}")
        else:
            messagebox.showwarning("添加失败", f"文件夹添加失败（可能重名）：\n{os.path.basename(path)}")

    def _library_install(self):
        """从仓库安装 Mod（旧接口，转发到面板）"""
        cur = self.library_panel._current_entry()
        if not cur:
            messagebox.showinfo("提示", "请先在仓库中选择一个 Mod")
            return
        _, item = cur
        detected = item.get("libraryKey", "unknown")
        self._library_install_to_target(self.library_panel, item["name"], detected)

    def _library_install_to_target(self, panel, name, detected_type):
        """智能确认安装：检测类型 → 确认目标 → 安装"""
        TYPE_LABELS = {
            "paks_mods": "~mods (PAK)",
            "ue4ss_mods": "UE4SS Mods",
            "palschema": "PalSchema",
            "unknown": "无法自动判断",
        }
        TYPE_KEYS = ["paks_mods", "ue4ss_mods", "palschema"]

        detected_label = TYPE_LABELS.get(detected_type, "无法判断")
        can_auto = detected_type in TYPE_KEYS

        # 获取目标目录路径
        target_path = ""
        if can_auto:
            target_path = self.mod_dirs.get(detected_type, {}).get("path", "")

        # 构建确认对话框
        dlg = tk.Toplevel(self.root)
        dlg.title("安装确认 - " + name)
        dlg.configure(bg=Theme.BG)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)

        ttk.Label(dlg, text=f"安装 Mod: {name}",
                 style="Heading.TLabel", background=Theme.BG
                 ).pack(padx=20, pady=(15, 10))

        info_frame = ttk.Frame(dlg)
        info_frame.pack(padx=20, pady=(0, 10), fill="x")

        # 检测结果
        detect_color = Theme.GREEN if can_auto else Theme.YELLOW
        icon = "✅" if can_auto else "⚠️"
        ttk.Label(info_frame,
                 text=f"{icon} 自动检测类型：{detected_label}",
                 foreground=detect_color, background=Theme.BG,
                 font=("Microsoft YaHei UI", 10, "bold")
                 ).pack(anchor="w")

        if can_auto and target_path:
            ttk.Label(info_frame,
                     text=f"📂 安装到：{target_path}",
                     foreground=Theme.FG_MUTED, background=Theme.BG,
                     wraplength=450, font=("Microsoft YaHei UI", 9)
                     ).pack(anchor="w", pady=(5, 10))
        else:
            ttk.Label(info_frame,
                     text="无法自动判断类型，请手动选择目标目录",
                     foreground=Theme.YELLOW, background=Theme.BG
                     ).pack(anchor="w", pady=(5, 10))

        # 手动选择区域
        choice_frame = ttk.Frame(dlg)
        choice_frame.pack(padx=20, pady=(0, 5), fill="x")
        ttk.Label(choice_frame, text="目标目录：", background=Theme.BG
                 ).pack(side="left")
        self._install_target_var = tk.StringVar(value=detected_type if can_auto else "")
        target_combo = ttk.Combobox(choice_frame,
                                    textvariable=self._install_target_var,
                                    values=TYPE_KEYS, state="readonly", width=20)
        target_combo.pack(side="left", padx=5)
        if can_auto:
            target_combo.set(detected_type)

        # 按钮
        btn_frame = ttk.Frame(dlg)
        btn_frame.pack(pady=(10, 15))

        def do_install():
            chosen = self._install_target_var.get()
            if chosen not in TYPE_KEYS:
                messagebox.showwarning("无效选择", "请选择一个目标目录")
                return
            target_dir = self.mod_dirs.get(chosen, {}).get("path", "")
            if not target_dir or not os.path.isdir(target_dir):
                messagebox.showwarning("目录不存在",
                                      f"目标目录不存在：\n{target_dir}\n\n请先自动检测游戏路径")
                return

            dlg.destroy()
            # 执行安装：从仓库子目录找到 mod
            src_lib_key = detected_type if detected_type in ModLibrary.TYPE_DIRS else None
            src_path = ModLibrary.find(name)
            if not src_path:
                self.status_var.set(f"仓库中找不到: {name}")
                return

            if chosen == "ue4ss_mods":
                result = ModManager.ue4ss_install(target_dir, src_path)
            else:
                result = ModLibrary.install_to(name, target_dir, lib_key=src_lib_key)

            # 刷新对应面板
            if chosen in self.tabs:
                self.tabs[chosen].refresh()
            self.library_panel.refresh()
            self._update_dir_status()

            if result:
                self.status_var.set(
                    f"已从仓库安装: {name} → {TYPE_LABELS.get(chosen, chosen)}")
                # 自动切换到安装目标 tab
                if chosen in self.game_tab_order:
                    idx = self.game_tab_order.index(chosen)
                    self.notebook.select(idx)
            else:
                self.status_var.set(f"安装失败（可能已存在）: {name}")

        ttk.Button(btn_frame, text="✅ 确认安装",
                  command=do_install,
                  style="Accent.TButton").pack(side="left", padx=5)
        ttk.Button(btn_frame, text="取消",
                  command=dlg.destroy).pack(side="left", padx=5)

        center_window(dlg, 480, 300 if can_auto else 320)
        dlg.wait_window()

    def _library_delete(self):
        """从仓库删除（通过面板的右键菜单已实现，这里保留兼容）"""
        self.library_panel._delete()

    def _library_backup(self):
        """将当前游戏中的 Mod 备份到仓库"""
        panel = self._get_active_panel()
        if not panel or not panel.dir_path:
            messagebox.showwarning("未设置目录", "请先切换到游戏 Mod 标签页")
            return
        cur = panel._current_entry()
        if cur:
            _, entry = cur
            path = entry["path"]
            lib_key = panel.tab_key
            name = ModLibrary.add(path, lib_key)
            if name:
                self._library_refresh()
                self.status_var.set(f"已备份: {name}")
            else:
                self.status_var.set(f"备份失败（可能重名）: {entry['name']}")
        else:
            messagebox.showinfo("提示", "请在左侧列表中选中一个要备份的 Mod")

    def _library_edit_note(self):
        """编辑仓库中选中 Mod 的备注"""
        self.library_panel._edit_note()

    def _on_close(self):
        geom = self.root.geometry()
        try:
            w = geom.split("x")[0]
            h = geom.split("x")[1].split("+")[0]
            self.settings["window_geometry"] = f"{w}x{h}"
        except Exception:
            pass
        self.settings["active_tab"] = self.notebook.index("current")
        self.settings["game_root"] = self.game_root
        self.settings["ue4ss_hide_system"] = self.hide_system_var.get()
        for k in self.mod_dirs:
            self.settings["mod_dirs"][k] = self.mod_dirs[k]["path"]
        Settings.save(self.settings)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    app = PalworldModManager()
    app.run()
