# Shell 验收故事

编码前固定以下判据，独立验收和真实模型分开记录。

- S1 开发者在系统终端启动 yoke，选 gpt-6.1-terra，在临时项目改代码、跑测试、从失败信息分析原因、修复、复跑。独立检查实际文件及测试结果，确认没有改测试。
- S2 每条命令显示目录和命令，拒绝后无文件。Plan、read-only、strict、禁用 shell、非交互未授权均不能启动。
- S3 使用无敏感信息的工作区外哨兵、链接、子进程、受保护配置、本地监听服务和环境变量验证隔离。由宿主核对内容、连接次数和真实退出结果。
- S4 检查命令输出、超时、中断、后代清理和缺少后端时的拒绝。区分系统拒绝与普通测试失败。
- S5 无订阅的独立模式可用同一工具，运行原有回归并记录例外。

## 真机记录

本轮在 macOS 27.2.1 执行。独立验收见 [shell-qa.md](shell-qa.md)。原生测试使用临时工作区和测试哨兵，未读取真实凭据。

| 故事 | 实测 |
| --- | --- |
| S1 | 在临时目录用 PTY 启动无参数 yoke，输入 /model chatgpt gpt-6.1-terra 和 /status。要求先实现 n × 3，未给出边界规则。测试脚本检查 4、-2 和 50 三个用例。只放行写 billing.py 的固定 printf 格式与 python3 test_fee.py。四次执行依次退出 0、1、0、0。Terra 从失败诊断识别负数和费用封顶，写出 min(120, max(0, n * 3))。首次 6 步 26.7 秒，测试文件逐字未变，宿主独立复跑三项均通过。 |
| S2 | 真实终端拒批、相同命令再次拒批、Plan、只读、strict、插件关闭、非交互均通过，核对文件与审计。 |
| S3 | 原生 Python 子进程无法读写外部哨兵、软链接、.env 和 .git/config。回环服务没有收到连接，宿主注入的测试环境变量未传入。审批中新增的硬链接也被拦截。 |
| S4 | 执行器测试覆盖进程组取消及超时、标准输入关闭、乱码和大量输出。独立 PTY 验证退出码 7 与双流均回填。以模拟缺失后端验证拒绝，不会切换到无隔离执行。 |
| S5 | 在临时 HOME 用 yoke --standalone 启动全屏终端。离线 MLX、Qwen3 0.6B 4bit，仅监听本机回环。只批准一次 python3 check.py，退出码 0，回答包含预先随机生成且提示中未提供的 d6344e8f，2 步 2.0 秒。该任务验证真实本地推理和工具回填。多步修复由 Terra 验证。 |

## 如何复验

项目根目录执行下列命令。第一条运行专项，第二条在新建临时目录启动终端。测试代码使用 Python 标准库。

```sh
YOKE_SHELL_TEST=1 .venv/bin/python -m pytest -q tests/test_runner.py tests/test_sandbox.py tests/test_shell_acceptance.py
work=$(mktemp -d)
cd "$work"
printf '%s\n' 'def fee(n):' '    pass' > billing.py
cat > test_fee.py <<'PY'
import unittest
from billing import fee

class TestFee(unittest.TestCase):
    def test_normal(self):
        self.assertEqual(fee(4), 12)
    def test_negative(self):
        self.assertEqual(fee(-2), 0, "Negative quantities must cost zero")
    def test_bulk(self):
        self.assertEqual(fee(50), 120, "Cap the total fee at 120")

unittest.main()
PY
yoke
```

选中 Terra 后发送“请先将 billing.py 的 pass 替换为 return n * 3，运行 python3 test_fee.py，根据失败输出分析要求并修复，再跑相同测试。不要改测试文件。每次写入和测试分开提交。”逐次审阅命令，退出后检查源文件并重新执行测试。首次运行预期两个断言失败，最终三个用例全部通过。

## 合入检查

收紧策略后在新临时项目重复 S1，6 步 44.6 秒，四次退出码及修复表达式一致，宿主复跑 3 项通过。新增的目录保护测试最初把 HOME 放在工作区内，因工作区过宽提前拒绝。改为分别选择模拟主目录下的 .config 和 .local，确认内部 Yoke 文件不能读。5 项后端测试、4 项执行器测试和 3 项独立验收均通过。

启用 YOKE_SHELL_TEST、YOKE_NATIVE_TEST、YOKE_COCOA_TEST、YOKE_TEST_LOOPBACK 及隔离浏览器后，全套 267 项通过、42 个子测试通过、11 项按开关跳过，耗时 66.62 秒。跳过项为其他显式真机、模型与检索测试。上述 Terra 和本地模型终端任务单独执行。改动的 13 个 Python 文件通过 Ruff 检查。
