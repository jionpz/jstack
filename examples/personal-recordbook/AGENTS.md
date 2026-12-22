# 记录簿（个人项目自足入口样例）

- 所有记录读写都经过 [src/records/store.js](src/records/store.js)，写入标题前复用 `validateTitle`。存储格式与旧版兼容要求见 [docs/storage.md](docs/storage.md)。
- 日常检查运行 `npm test`（`node --test`）。涉及保存、校验或恢复时加跑 `npm run test:storage`，实际读写旧格式样例 [test/fixtures/legacy-v1.json](test/fixtures/legacy-v1.json) 并验证失败写入不破坏原文件。
- 不兼容修改磁盘 JSON 结构或增加外部/云同步前先确认。
- 本地任务按请求在本地完成，不主动创建远端 Issue 或 PR；需要远端 PR 时核对最新候选检查并停在合并前。
