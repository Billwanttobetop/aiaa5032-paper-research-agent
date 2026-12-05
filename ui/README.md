# 网页 UI

同一应用通过右上角切换「对话 / 后台」，默认不并排。

- 左侧：可收起、展开、调宽的本地项目栏；文件夹内独立保存 chats/、papers/、notes/、searches/。
- 对话：AI 气泡支持 Markdown 标题、列表、表格、代码与链接；不再通过下拉选择范围，依据所选附件与问题进入搜索、阅读或比较。
- 右侧文件与笔记：只显示当前文件夹内容；勾选后成为输入框附件，支持多选、移除与刷新恢复，点击名称预览。
- 阅读：点论文或引用页码弹出 PDF，侧边继续原聊天；关闭后聊天保留。
- 后台：真实 A/B/C/D 步骤、状态与停止原因；模型流式公开输出只保留最新一行。原始输入输出默认收起，工具统计放次级页。
- 更多：保留项目管理、笔记、自由对话与跨论文高级问答。

```bash
cd team
python3 -m ui.server --port 8770
```

需要 Python 3.10–3.13 和 requirements.txt。根目录 run.py 调用同一服务；本机 .deps 在启动时加入路径。

## 工具接入

A 为 Full10 SDK；本地上传是 D 的逐页文本适配，未实现通用表格结构抽取。B 使用队友 v2 SourceAware，中文查询通过其 Variants 扩展点整理；C 使用队友原版检查。D 根据实际缺失项补检：方法字段已有 A 引用时精确取回原文；不完整的数值条件保留 unknown 并有界停止。

GET /api/tools 返回当前真实执行记录和进程计数。调用开始、模型公开文本更新与结束均可被轮询观察，不用动画模拟。模型内部推理字段不显示。缓存复用不会计成一次新的模型调用。

常用接口：/api/meta、/api/ask、/api/search（可传 seed_paper_id）、/api/project/files、/api/chats、/api/paper/{id}/pdf、/api/paper/{id}/pages。前端路径 /tools 仅用于兼容，仍进入同一页面切换视图。

七种示范方案、论文与实跑记录见 [demo](../../demo/README.md)。

当前选择接口：GET /api/project/context，POST /api/conversation；笔记预览 GET /api/project/content。文本笔记使用版本化逻辑片段，标为笔记来源，不伪造 PDF 页码。Markdown 使用本地 Marked 17.0.5，并重建允许的元素与链接，禁用原始 HTML 执行。
