# -*- coding: utf-8 -*-
"""Friendly error dialogs: one-line Chinese summary + collapsible raw details.

The panels' ``_on_fail`` handlers call :func:`show_error` instead of dumping
the raw exception text into a message box. The raw text is kept verbatim in
the dialog's "Show Details" area (and in the panel log), so nothing is lost
for troubleshooting while the first thing the user sees is a short Chinese
explanation with a hint.
"""
from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

# (keywords_any, summary, hint) — checked in order; first hit wins.
_RULES: list[tuple[tuple[str, ...], str, str]] = [
    (
        ("No template found for residue", "PDBFixer", "addMissingHydrogens",
         "addMissingAtoms", "could not match", "replaceNonstandardResidues"),
        "受体结构准备失败：蛋白含有非标准残基、缺失原子或异常链。",
        "建议换用结构完整的 PDB（可先补齐缺失残基/去掉多余配体后再试）。",
    ),
    (
        ("clWaitForEvents", "OpenCL", "clCreateContext", "clBuildProgram"),
        "GPU（OpenCL）计算出错：多为显卡驱动或多显卡选择问题。",
        "程序会自动尝试其他计算平台；若仍失败，请关闭占用显卡的程序或更新显卡驱动后重试。",
    ),
    (
        ("out of memory", "cudaErrorMemoryAllocation", "CUDA_ERROR_OUT_OF_MEMORY",
         "CUDA error", "CUDA"),
        "GPU（CUDA）计算失败或显存不足。",
        "可改用更小的体系/更短模拟时长，或关闭其他占用显卡的程序后重试。",
    ),
    (
        ("No module named", "ModuleNotFoundError", "ImportError"),
        "运行环境缺少组件。",
        "请确认通过「一键安装.bat」完整安装（envs 环境完整），或重新安装后再试。",
    ),
    (
        ("mk_prepare_receptor", "receptor_cli", "缺少 meeko"),
        "受体准备组件（meeko）不可用。",
        "请确认安装目录下 envs\\aidd_cadd 环境完整，或重新运行一键安装。",
    ),
    (
        ("Vina 未返回结果", "vina", "Vina"),
        "分子对接引擎（Vina）没有返回结果。",
        "请检查受体/配体文件与盒子参数（盒子是否覆盖配体）后重试。",
    ),
    (
        ("PDBQT", "SMILES 无法解析", "无法解析配体", "配体缺少 3D 坐标",
         "配体文件无法解析", "无法解析"),
        "配体文件解析失败。",
        "请检查配体格式（SMILES/SDF/MOL/MOL2/PDB/PDBQT）与内容是否正确。",
    ),
    (
        ("PLIP", "plip"),
        "相互作用分析（PLIP）失败：不影响对接打分，但接触列表可能为空。",
        "可展开详情查看原因；多为配体/受体结构特殊导致，通常可忽略。",
    ),
    (
        ("PyMOL", "pymol"),
        "高清渲染（PyMOL）失败。",
        "请确认安装目录下 envs\\pymol_render 环境完整；出图失败不影响对接结果与 Excel。",
    ),
    (
        ("轨迹帧数不足",),
        "轨迹帧数不足（少于 2 帧），无法分析。",
        "生产模拟时间太短（每 10 ps 才写一帧），请加长模拟时长后重试。",
    ),
    (
        ("没有可用的 OpenMM 计算平台", "OpenMMException", "OpenMM"),
        "分子动力学计算引擎（OpenMM）出错。",
        "请展开详情查看原因；常见为显卡驱动/显存问题，可关闭其他占显卡程序后重试。",
    ),
    (
        ("MD 进程异常退出", "MD 依赖未就绪"),
        "分子动力学进程异常退出或环境未就绪。",
        "请确认通过一键安装完整安装了 envs\\md_env，并展开详情查看最后几行报错。",
    ),
    (
        ("PermissionError", "Access is denied", "拒绝访问", "Permission denied"),
        "没有写入权限。",
        "请更换保存位置（避免系统保护目录或被占用的文件夹）后重试。",
    ),
    (
        ("文件不存在", "FileNotFoundError", "No such file", "不存在：", "不存在:"),
        "找不到所需文件。",
        "请检查文件是否被移动、改名或删除，重新选择后再试。",
    ),
    (
        ("Timeout", "timed out", "超时"),
        "操作超时。",
        "可能是磁盘/杀毒软件占用或外部程序无响应，请稍后重试。",
    ),
]


def friendly_message(raw: str) -> tuple[str, str]:
    """Return ``(summary, hint)`` in Chinese for a raw error message."""
    text = str(raw or "").strip()
    if not text:
        return ("操作失败。", "未获取到错误详情，请重试或把日志发给维护者。")
    for keys, summary, hint in _RULES:
        if any(k in text for k in keys):
            return (summary, hint)
    first = text.splitlines()[0].strip()
    if len(first) > 110:
        first = first[:110] + "…"
    return (f"操作失败：{first}",
            "可展开「显示详情」查看完整报错；若反复出现，请把详情发给维护者。")


def show_error(parent, title: str, raw: str) -> None:
    """Show a critical dialog: Chinese summary + hint + collapsible raw text."""
    summary, hint = friendly_message(raw)
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Critical)
    box.setWindowTitle(title)
    box.setText(summary)
    if hint:
        box.setInformativeText(hint)
    box.setDetailedText(str(raw or ""))
    box.setStandardButtons(QMessageBox.Ok)
    box.exec()
