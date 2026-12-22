# 贡献与本地检查

无需安装任何 AI 插件或 JStack。准备 Node.js（支持 `node:test`）和 Git 即可克隆工作。

## 常用命令

```sh
# 1. 运行单元测试与权威反例
npm test

# 2. 单独运行权限与统计口径反例
npm run test:records

# 3. 对照目标分支检查规约/反例/治理文件是否被候选顺手修改
sh scripts/check-rule-changes.sh --base origin/main
```

## 提交评审

按 [.github/pull_request_template.md](.github/pull_request_template.md) 附上实际命令输出、允许/拒绝/无副作用结果及是否触碰 [docs/adr/0012-record-access.md](docs/adr/0012-record-access.md) 或 [docs/records.md](docs/records.md)。不要预填“通过”。
