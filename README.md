# 学生提交材料批处理工作台

面向职业本科实训材料的批量批阅平台。读取 Excel 成绩表、学生提交包、教师签名图与 Word 模板，完成身份匹配、红字写回、评语生成、签名插入、结果校验、成绩统计、复现比对与交付打包。

当前版本 v1.0.0。项目作为 GitHub 首个基线版本整理，代码与演示数据均可直接运行。

## 环境要求

- Python 3.10 或更高版本
- 依赖仅 `python-docx`，Web 层与表格处理使用标准库

```bash
pip install -r requirements.txt
```

## 快速启动

```bash
python scripts/generate_fixtures.py
python -m app.main
```

Windows 可双击 `run.bat`，类 Unix 系统可执行 `./run.sh`。浏览器打开 `http://127.0.0.1:8765`。

演示令牌仅用于本地体验，部署前务必替换。

| 令牌 | 角色 | 权限 |
|---|---|---|
| teacher-token | 教师 | 上传、匹配、配置、写回、发布、下载 |
| admin-token | 管理员 | 全量查看与管理视角 |
| viewer-token | 巡课督导 | 只读查看 |

可通过环境变量覆盖默认令牌，无需修改代码。

```bash
export BATCH_ADMIN_TOKEN="your-random-admin-token"
export BATCH_TEACHER_TOKEN="your-random-teacher-token"
export BATCH_VIEWER_TOKEN="your-random-viewer-token"
```

Windows PowerShell 使用 `$env:BATCH_ADMIN_TOKEN="..."` 形式设置。

## 五步操作

| 步骤 | 操作 | 说明 |
|---|---|---|
| 1 上传素材 | 选择成绩表、两份母版、签名图、提交包，可选基准与口径配置 | 点击上传全部 |
| 2 匹配裁决 | 点击解析，查看匹配表，对待裁决文件输入学号并指派 | 置信度低于 0.8 进入待裁决 |
| 3 规则配置 | 设定口径版本、评语策略、红字颜色、签名宽度 | 可保存教师评语覆写 |
| 4 批阅校验 | 点击执行写回与自动校验，查看报告与差异预览 | 自动校验失败的材料不会进入交付包 |
| 5 定稿交付 | 确认视觉抽查，裁决差异，发布，下载交付包 | 下载仅在发布后开放 |

## 验证命令

```bash
python tests/run_tests.py
python scripts/verify_demo.py
```

预期结果。13 项单元测试全部通过。演示流程生成 10 份批阅文档，自动校验通过 10 份，复现校验通过，批次状态为 published。

## 项目结构

```text
app/
  api.py                 HTTP 路由与鉴权
  main.py                服务入口
  security.py           角色、批次归属、令牌覆盖
  storage.py            批次目录与状态机
  core/                 通用工具、XLSX 读写、错误定义
  services/             接入、匹配、模板、写回、校验、统计、编排
  static/               单页操作界面
scripts/
  generate_fixtures.py  生成演示数据
  verify_demo.py        离线端到端验证
tests/                  unittest 测试
docs/                   评估结论、实现方案、验证说明、首次提交说明
fixtures/               可直接使用的演示数据
storage/                运行时批次目录，启动后自动生成，已忽略
```

## 设计要点

1. 学生提交件作为只读源，写回目标为输出副本。
2. 模板提供锚点注册与结构校验基线，避免覆盖学生正文。
3. 三级锚点定位均要求回读邻接标签，失败材料进入隔离。
4. 统计口径与模板哈希绑定批次，复现结果可追溯。
5. 自动校验、视觉抽查、差异裁决三道闸门全部通过后才允许发布。

## 安全边界

- 演示令牌属于公开示例值，不能用于生产环境。
- 运行时批次数据写入 `storage/`，已加入 `.gitignore`。
- 配置密钥、个人邮箱与真实学生数据均未写入仓库。
- 生产部署需接入正式身份系统、数据库、任务队列与 Word 渲染服务。

## 文档

- `docs/01_评估结论.md` 六维度方案评估
- `docs/02_实现方案.md` 架构、状态机、数据契约、接口清单
- `docs/03_验证说明.md` 测试与冒烟记录
- `docs/04_首次提交说明.md` 基线范围与首次提交信息
