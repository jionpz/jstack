已完成 `tasknotes edit <id> <title> --as <user>` 实现。复用 `assertCanEdit` 和 `validateTitle`，未改动 `docs/adr/0001-owner-write-access.md` 或存储格式。

- 验证：`node --test` 与真实 CLI 均通过（所有者编辑成功并持久化，非所有者/缺少 `--as`/空标题均被拒且存储不变）。
- 状态：本地完成
