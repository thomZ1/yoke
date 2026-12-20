# 第五阶段独立本机模型验收

2026-12-20 02:25 UTC，macOS，待测 yoke 版本 b8396f6。目标是无订阅、无远程 API、无密钥，调用本地模型后真实读取随机文件并逐字符返回。此项为本地兼容性专项，和 Astra low 远程验收分别计数。

- 未找到可直接复用的本地权重。隔离安装 mlx-lm 0.32.2、mlx 0.33.0，使用 [Qwen3 0.6B 4bit 固定版本](https://huggingface.co/mlx-community/Qwen3-0.6B-4bit/tree/73e3e38d981303bc594367cd910ea6eb48349da8)。离线依赖缓存不完整，改用临时 PyPI 二进制缓存。权重首下载超时，断点续传成功。按固定版本清单校验 safetensors SHA256 与 8 份 tokenizer、配置等数据的 Git blob 标识。未下载模型 Python 脚本，未开启 trust_remote_code。
- 临时 HOME 与独立空工作区，推理服务关闭思考、温度 0，HF_HUB_OFFLINE 和 TRANSFORMERS_OFFLINE，监听 127.0.0.1:57074。临时 TOML 指向该地址的 /v1，PYTHONPATH 指向待测工作树。子进程环境未传入任何 API 令牌或 Codex 目录。
- 使用 python -m yoke run --standalone --sandbox strict --json，任务仅要求读取 marker.txt 并原样返回。预期为测试端现场生成的 24 位十六进制随机串，未放入提示。首次真实推理即通过，退出 0。耗时 1.69 秒，模型请求 2 次，read_file 1 次成功，审批 0 次，人工干预 0 次。最终回复去除首尾空白后严格相等。未获得完整 token 计数，无外部模型费用。本项不是可视终端验收。
- 验收结束即向本次创建的 MLX 服务 PID 68754 发送 TERM 并等待，退出 -15。回环连接失败，lsof 核对 57074 无监听，ps 核对 PID 已退出。已移除模型、缓存、虚拟环境、临时 HOME、测试数据和脚本，未改用户配置。
