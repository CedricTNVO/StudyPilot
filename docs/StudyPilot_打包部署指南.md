# StudyPilot 打包部署到其他电脑指南（仅 Windows）

## 一句话结论
在你这台电脑上跑**一条命令**打包，然后把 `dist\StudyPilot\` **整个文件夹**拷到别的电脑，
双击里面的 `StudyPilot.exe` 就能用——**对方电脑不需要装 Python，也不需要联网**。

---

## 1. 打包（在你这台电脑做一次）

```powershell
cd "<项目目录>"
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

这条脚本会自己做 4 件事：装打包工具 → 构建 exe → **用打包出来的 exe 跑一次自检** → 告诉你是成是败。

看到 `打包验证通过` 就成了。产物在：
```
StudyPilot\dist\StudyPilot\
├── StudyPilot.exe        ← 双击这个
├── _internal\            ← 运行库、Qt、config、modules（不能删）
└── ...
```

体积大约 200–400 MB（Qt 比较大，正常）。

---

## 2. 拷到别的电脑

**必须整个文件夹一起拷**，不能只拷 exe。

- 推荐：把 `dist\StudyPilot\` 改名成 `StudyPilot\`，放 U 盘或局域网共享，拷到对方机器的
  `<项目目录>\`（或任意位置，**不要放 Program Files**，放只读目录会有权限麻烦）
- 想更美观：压缩成 zip 发过去，对方解压后用

对方电脑要求：
- Windows 10 / 11，64 位
- **不需要** Python、不需要网络
- 有麦克风（内置的就行）

---

## 3. 对方电脑第一次运行

1. 双击 `StudyPilot.exe`
   - 第一次会慢几秒（解压临时文件），正常
2. Windows 弹窗问"是否允许访问麦克风" → **允许**
   - 没弹窗就去：设置 → 隐私和安全性 → 麦克风 → 打开"允许桌面应用访问麦克风"
3. 出现主界面后点右上角 **启动**

**数据存在哪**（不在程序目录，避免权限问题）：
```
C:\Users\<用户名>\AppData\Local\StudyPilot\Data\
├── Database\studypilot.db    所有记录
├── Charts\                   导出的曲线图 PNG / CSV
├── Backups\                  备份
├── Exports\                  导出
├── Logs\                     日志
└── smoke_report.txt          自检结果（跑过自检才有）
```
换电脑想保留历史：把这台机器的 `Data` 文件夹整个拷到新电脑同样位置即可。

---

## 4. 打包最容易踩的 3 个坑（已在本项目修好）

| 坑 | 表现 | 修法 |
|---|---|---|
| **模块是动态加载的** | 打包后报 `ModuleNotFoundError: modules.audio.dsp` | `pack\StudyPilot.spec` 里用 `collect_submodules("modules")` 显式收集，并把 `modules/` 作为数据一起打进去 |
| **麦克风库带原生 DLL** | 打包后打开麦克风失败/找不到 portaudio | spec 里 `collect_data_files("sounddevice")` |
| **数据写进程序目录** | 装到 Program Files 后无法写数据库 | `main.py` 已改成默认写 `%LOCALAPPDATA%\StudyPilot\Data`，与程序目录无关 |

> 首次交付我把 `DEBUG_CONSOLE = True` 开着（双击时会带一个黑窗口，能看到报错）。
> 确认没问题后想关掉：编辑 `pack\StudyPilot.spec` 把 `DEBUG_CONSOLE` 改成 `False`，重新打包。

---

## 5. 打包后打不开/报错，怎么自己查

**第一步永远先跑自检**（不用界面、不用麦克风）：
```powershell
cd 到 dist\StudyPilot 目录
.\StudyPilot.exe --smoke
```
它会把 11 项检查写进 `%LOCALAPPDATA%\StudyPilot\Data\smoke_report.txt`，哪行 FAIL 就是问题所在：

| FAIL 项 | 大概率原因 |
|---|---|
| 核心表齐全 + 迁移生效 | 数据库文件损坏 → 删掉 Data 目录重试，或用备份恢复 |
| 模块动态发现成功 | `modules` 没打进包 → 检查 `_internal\modules\` 是否存在 |
| 模块面板加载 | Qt 相关模块没收集全 → 在 spec 的 hiddenimports 里补对应 Qt 模块 |
| 音频样本落库 | 麦克风不可用/权限没开 |

其他常见现象：
- **双击没反应、没窗口**：先看有没有黑窗口报错；没有就执行上面 `--smoke` 看输出
- **杀软/SmartScreen 拦截**：因为没有数字签名。点"更多信息 → 仍要运行"，或把文件夹加到杀软白名单
- **换台电脑就崩溃**：多半是缺 VC++ 运行库，装一下 "Microsoft Visual C++ 2015-2022  redistributable (x64)"

---

## 6. 更新版本

1. 在你电脑上改代码 → 重跑 `scripts\build.ps1`
2. 把新的 `dist\StudyPilot\` 拷过去**覆盖程序文件**
3. **不要删** 对方机器的 `%LOCALAPPDATA%\StudyPilot\Data\` —— 历史记录都在里面；
   数据库自带版本号，新程序第一次启动会自动把旧库升级到新表结构

---

## 7. 卸载

删掉程序文件夹即可。想连数据一起清掉，再删：
`%LOCALAPPDATA%\StudyPilot\`

---

## 8. 已知限制（说清楚，免得误会）

- **打包这一步我在这台沙箱里没法替你实跑**：沙箱装不下 Qt。我已验证的是
  ① 源码模式自检 **11/11 全通过**；② 102 项自动化测试全绿；③ spec 与脚本已针对上述 3 个坑写好。
  所以：**你第一次跑 `build.ps1` 的结果很关键**，失败就把 `smoke_report.txt` 和控制台报错发我，我直接修。
- **单机软件**：每台电脑各存各的数据，没有汇总看版（按你定的"不上云"原则）
- **估算分贝未校准**：显示值是"相对电平 + 偏移量"，等你实测告诉我安静/朗读两个数字，
  我把 `spl_offset_db` 定准，40/50/60/70/80 档位才真正对应现实响度
