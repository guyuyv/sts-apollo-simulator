# STS Apollo Simulator

[English](README.md) · 简体中文

这是一个不需要启动《杀戮尖塔》原版的 C++17 模拟器。通过 Python 接口，你可以给定种子开局，读取玩家能看到的局面，选一个合法动作，让模拟器直接推进到下一个决策点。

- 支持铁甲战士、静默猎手、故障机器人和观者。可设置进阶 0–20，验证主要集中在进阶 20 和第四幕。
- 手牌、怪物、地图和选项等信息分布在 15 张实体表中。动作掩码标明 146 行中哪些在**当前决策**可选。
- 可以克隆单局比较不同选择，也可以用 `VecEnv` 并行推进多局，读取自动重置前的终局观测。

模拟器和公开测试不依赖 Steam、Java、游戏文件或 GPU。仓库不含训练好的模型。

在四职业各一局的 A20 对拍中，Apollo 回放相同操作的速度约为[原版（固定 60 Hz）](docs/fixed-frame.md)的 **4,500 倍**。四局均在第一幕结束，原版耗时包含动画和通信等待。该倍数不代表训练加速比。

## 构建与测试

已在 Ubuntu 22.04、GCC 11、CPython 3.10 和 NumPy 1.x 上验证。仓库固定的 pybind11 版本早于 Python 3.11，建议使用以下系统环境。GitHub 的源码压缩包不含子模块内容，请用 Git 克隆。

```bash
sudo apt install git build-essential cmake python3-dev python3-numpy
git clone --recurse-submodules --shallow-submodules https://github.com/guyuyv/sts-apollo-simulator.git
cd sts-apollo-simulator
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DSTS_PYTHON=ON -DPYTHON_EXECUTABLE=/usr/bin/python3
cmake --build build -j2
export PYTHONPATH=build
/usr/bin/python3 -m unittest discover -s tests
```

如果克隆时没拉取依赖，在仓库根目录执行 `git submodule update --init --depth 1`。只用 C++ 时可省略两个与 Python 有关的 CMake 参数。`build/sts_replay` 每行接受一条 JSON 请求，例如 `echo '{"op":"policy_schema"}' | build/sts_replay`。

## 走一步

在刚才的终端里用 `/usr/bin/python3` 运行：

```python
import sts_env

env = sts_env.Env()
env.reset(47, 20, character="SILENT")
frame = env.observe()
legal = frame["mask"].nonzero()[0]
print(legal.tolist())  # [0, 1, 2, 3]
row = int(legal[0])
accepted = env.step(frame["decision_id"], row)
print(accepted, env.observe()["decision_id"])  # True 2
```

每次行动后都要重新读取观测，旧决策编号会被拒绝。注意两个返回值的含义相反：`Env.step` 返回 `True` 表示**执行成功**，`VecEnv.step` 的某个位置为 `True` 表示**该局动作被拒绝**。详见 [v10 接口说明](docs/env.md)，包括批量示例、表偏移、缺失值和终局缓冲区。v10 指观测协议版本，不是软件发行版本。

## 验证范围与已知差异

[验收报告](docs/v10-acceptance.md) · [原版对拍](docs/fixed-frame.md) · [CommunicationMod 补丁](docs/communication-observation.md) · [回放片段](docs/apollo-replay.md)

干净克隆可运行 164 项测试，另有 72 项依赖本地录像，默认跳过。仓库不分发原版录像。维护者另用 105 份录像对拍，190 个观测字段和 44 个必需动作分支各至少匹配过一次。**仍有 5 处已知差异**，涉及钥匙获取、卡牌顺序等。覆盖结果不代表每局都与原版完全一致，也不是胜率评测。实机对拍需自行安装原版游戏。

## 来源与许可

采用 [MIT 许可证](LICENSE.md)。本项目基于 [Brian Blakely 的四职业模拟器 `482b3ef`](https://github.com/bpblakely/sts_lightspeed/tree/482b3ef29c93746ada7d6fd0fd16885d7cc30b1f)，其上游为 [gamerpuppy 的 sts_lightspeed](https://github.com/gamerpuppy/sts_lightspeed)。Apollo 从该源码快照独立维护提交历史，主要改动包括规则修复、v10 接口、回放适配和回归测试。

可选的对拍工具依赖 [sts-lightspeed-toolkit](https://github.com/bpblakely/sts-lightspeed-toolkit)，并提供 [CommunicationMod](https://github.com/ForgottenArbiter/CommunicationMod) 的补丁（[MIT 声明](tools/communication_mod/LICENSE)）。子模块 [nlohmann/json](https://github.com/nlohmann/json) 和 [pybind11](https://github.com/pybind/pybind11) 遵循各自的许可证。

这是非官方项目，与 Mega Crit 无关联，未获其背书。《杀戮尖塔》及其游戏内容的权利归各自权利人所有。
