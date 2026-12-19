# M0 音频阈值可行性 spike 使用说明

目的：在正式开发阶段二音频模块前，用**真实麦克风**验证"同一套 dBFS 阈值是否可用"，
产出一份可回传评审的报告。此目录不属于核心运行时，不参与打包。

## 0. 前置（一次性）
```powershell
# Python 3.10+ 均可（3.14 已验证：sounddevice 为 py3-none wheel）
python -m venv .spike
.\.spike\Scripts\Activate
pip install sounddevice
```
允许 Windows 麦克风权限：设置 → 隐私和安全性 → 麦克风 → 允许桌面应用访问。

## 1. 先跑自检（证明数学与链路正确，不需要麦克风）
```powershell
python tools\audio_spike.py --selftest    # 期望 ALL PASS
python tools\audio_spike.py --fake        # 走通报告链路
```

## 2. 真机采集
```powershell
python tools\audio_spike.py --list                 # 看设备索引
python tools\audio_spike.py --device 0             # 交互式：10s 静默 / 15s 朗读 / 10s 噪声 / 拍手
# 可选：--device 1 --samplerate 48000 --phases 10,15,10 --out tools\spike_out
```
脚本只做电平统计，**不保存任何原始音频**（符合一期隐私约束）。

## 3. 产出
```
tools\spike_out\<时间戳>\
├── spike_report.md     # 分布表 + 建议阈值 + 结论 + 注意事项
└── spike_raw.json      # 每个分析窗口的 dBFS 原始序列
```

报告里重点看两行：
- **朗读/静默分离度**：≥12 dB 可用；6–12 dB 勉强（需放宽滞回）；<6 dB 不可用（必须逐设备试音）。
- **注意事项**：若提示"静默标准差 > 3 dB"，说明系统 AGC/降噪在干扰，先去声音设置里关掉增强再重测。

## 4. 回传与后续
把 `spike_report.md`（必要时加 `spike_raw.json`）回传，用于：
1. 修订《阶段二技术规范》§5.1 的 `config_defaults` 数值；
2. 判定 §5.3「试音向导」是必做项还是可选项；
3. 决定是否需要在 M1 前先解决 AGC 探测。

建议至少测 2 台目标机型（家用笔记本 + 学校机器，若涉及班级场景），每台各跑一次。

> 控制台中文若乱码属 GBK 问题，直接以 UTF-8 打开生成的 `spike_report.md` 即可。
