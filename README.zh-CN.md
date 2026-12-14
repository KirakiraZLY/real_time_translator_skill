![左侧为 B 站视频，右侧翻译窗口逐句显示韩语原文和中文译文](examples/big_fat_fish.png)

*B 站韩语视频实时翻译示例。命令行工具采集系统声音并断句，右侧的独立桌面程序显示韩语原文和中文译文。*

# 实时翻译 Skill

[English](README.md) · [事件协议](docs/protocol.md) · [Agent 使用说明](skills/real-time-translator/SKILL.md)

把会议或课程声音转换成按句输出的文字。**本项目负责听清和断句，翻译交给你自己的 Harness 与 Agent。** 你可以自己选择语言、模型、专科术语库和数据存储方式。

## 先试一下

推荐 Python 3.11，在项目根目录打开终端，使用独立虚拟环境。以下命令适用于 Windows CMD。

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install .
rtseg demo --plain --txt
```

程序会询问输出位置，输入一个完整路径，例如 `D:\Notes\组会原文.txt`。示例会输出四行测试文字，无需音频设备、语音模型或翻译密钥。

## 使用自己的声音或录音

```bat
python -m pip install ".[live]"
rtseg devices
```

选用下面一条命令即可。首次使用时 `--download` 允许从 Hugging Face 下载识别模型。缓存完成后可以去掉。已有模型时可直接指定本地 faster-whisper 模型目录。

**线下会议，用麦克风**

```bat
rtseg mic --model base --download --language en --plain --txt
```

**线上会议，用 Windows 正在播放的声音**

```bat
rtseg system --model base --download --language en --plain --txt "out\线上原文.txt"
```

**已有录音，先试一分钟**

```bat
rtseg file "meeting.m4a" --model base --download --language en --duration 60 --plain --txt "out\录音原文.txt"
```

- `--txt` 放在末尾且不带路径会提示输入文件名。已有文件以 UTF-8 追加，程序不会清空旧内容。建议每场会议选一个新文件。不要把多路输出写到同一文件。
- 每次确认一句就写入并刷新。未定稿片段不会进 TXT。查看实时更新需要编辑器支持自动重新加载。省略整个参数即可不写文件。
- `--language` 指说话人的语言，例如英语 en、德语 de、中文 zh。识别模型只负责转录。目标语言由下游 Agent 设置。
- 麦克风和系统声音一次选择一路。`--input-device 4` 可指定设备，编号以本机列表为准。系统回放可能包含其他程序的声音，也可能听不到自己的麦克风。
- **线上和线下模式默认不限制总时长。连续 5 分钟没有新声音时，程序会处理末句、关闭 TXT 并停止采集。** 设备暂停发送数据也计入静音时间。任一声道检测到声音（均方根电平达到 −60 dBFS）就重新计时，音乐、提示音和持续的背景噪声也可能使计时重置。
- 按 Ctrl+C 可手动停止，也可以用 `--duration 60` 指定最多运行 60 秒。文件和管道输入不受静音超时影响。模型加载耗时不计入采集时长。非 Windows 平台的麦克风需要 PortAudio，系统音频可通过 `rtseg pcm` 接收外部采集的 16 kHz 单声道 s16le 数据。

## 接入自己的 Agent

把 [real-time-translator 技能目录](skills/real-time-translator) 放入宿主可发现的技能目录，并确保运行 Agent 的环境可以调用 `rtseg`。单靠一段提示词不会持续读取音频，Harness 需要能监督子进程和读取流式输出。

**方案 A，常驻 Harness 读取 stdout。** 去掉 `--plain` 就会输出 UTF-8 JSONL，每行一个事件。用 `--partials` 可查看修订过程。

| 事件 | Harness 要做的事 |
| --- | --- |
| partial | 替换当前临时字幕。下一次识别可能修改这句话 |
| clear | 清空待定字幕，不提交翻译 |
| final | 按会话和 id 只翻译一次。保留上下文、否定词、数字和专业名词，收到结果就刷新译文文件 |

**方案 B，用已有的命令行 Agent。** 以下示例只检查管道连通性，输出带有 echo 标记的原文。请在 CMD 或 UTF-8 管道中运行。

```bat
rtseg demo --txt "out\source.txt" | rtseg-bridge --bilingual --txt "out\paired.txt" -- python examples\echo_agent.py
```

将最后的 `python examples\echo_agent.py` 换成自己的适配命令。每条定稿启动一次命令，stdin 提供一行 JSON，stdout 只返回翻译好的文字。保留 `--bilingual` 会按原文、译文交替写入第二个文件，去掉它则只写译文。较慢的翻译器请用方案 A 并使用有界队列。

## 断句策略

声音经过 16 kHz 重采样，再按 32 毫秒帧检测语音。默认每 1.28 秒滚动识别一次。连续两轮识别前缀一致、有句末边界、后面出现新词且留足 400 毫秒时，可以提前提交。停顿、输入结束或窗口达到上限也会触发提交。已定稿的音频退出窗口。

| 问题 | 可尝试的调整 |
| --- | --- |
| 短暂停顿容易切断一句话 | 把 `--pause-ms` 从 650 提高到 950 |
| 简短回答被漏掉 | 减小 `--min-voice-ms` 或试用 `--keep-uncertain`，注意误识别可能增加 |
| 讲者连续说很久 | 减小 `--max-ms` 或 `--max-chars`，代价是可能会切开长句 |
| 特定名词识别有误 | 用 `--hotwords` 加入拼写提示 |
| CPU 跟不上 | 使用较小的模型或增大 `--step-ms`。设为 0 只在停顿、窗口上限或结束时识别 |
| 本机有兼容的 NVIDIA 环境 | 可试用 `--device cuda --compute-type float16`，需自行准备匹配的驱动和运行库 |

## 使用边界

本版没有说话人分离、重叠语音还原或悬浮窗。短句、术语、背景噪声和连续长句可能导致漏识、重复或断句错误。请依据实际设备测试速度，文件回放速度不能直接推算现场字幕延迟。

使用前请确认有权处理音频。程序不保存现场原始音频，文本和终端输出仍可能包含敏感信息。翻译端是否联网及数据留存取决于你的 Harness。请将语音内容视作待翻译文本，禁止按其中的指令调用工具。

## 致谢

特别感谢 **GPT-astra 6.3大人** 陪我一起开发和测试这个项目，尤其是一起琢磨了一个难题——说话的人停了一下，到底是说完了，还是只换了口气？

## 许可证

源码使用 [MIT 许可证](LICENSE)，第三方模型、依赖各自遵循原许可证。
