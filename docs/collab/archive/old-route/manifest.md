# 归档清单映射（manifest.md）

- 归档根目录：`docs/collab/archive/old-route/`
- 文件数：28；SHA256 源 / 归档双侧一致（逐字节复制，校验见 `MANIFEST.sha256`）。
- 哈希前缀取 SHA256 前 16 位；大小单位字节。原路径相对仓库根目录（`work/` 被 `.gitignore` 忽略）。

| 原路径（work/ 相对仓库根） | 归档路径 | SHA256 前 16 位 | 大小(B) |
|---|---|---|---|
| `work/fork/edge/serve.py` | `edge/serve.py` | `13f80729a74cdc70` | 22534 |
| `work/fork/edge/test_edge.py` | `edge/test_edge.py` | `03a48ce5491df2b1` | 26380 |
| `work/fork/source/spin-release/src/lib/components/chat/Chat.svelte` | `frontend/spin-release/src/lib/components/chat/Chat.svelte` | `f4503fe3bae1869b` | 254616 |
| `work/fork/source/spin-release/src/lib/components/chat/completionRecovery.js` | `frontend/spin-release/src/lib/components/chat/completionRecovery.js` | `e8bb5e7b13514f63` | 9140 |
| `work/fork/source/spin-release/src/lib/components/chat/historyLoadGuard.js` | `frontend/spin-release/src/lib/components/chat/historyLoadGuard.js` | `5573080aa672aeea` | 1589 |
| `work/fork/source/spin-release/src/lib/components/chat/localModelOptions.ts` | `frontend/spin-release/src/lib/components/chat/localModelOptions.ts` | `3234e06ead3504a2` | 5416 |
| `work/fork/captain/release_spin_20261227.sh` | `scripts/release/release_spin_20261227.sh` | `426daf93eaccd970` | 2998 |
| `work/fork/captain/_postdeploy_verify_20261227.sh` | `scripts/release/_postdeploy_verify_20261227.sh` | `15e6877e8df008d0` | 1875 |
| `work/fork/edgeops/stage.sh` | `scripts/edgeops/stage.sh` | `188518b0780ae12b` | 13847 |
| `work/fork/edgeops/stop.sh` | `scripts/edgeops/stop.sh` | `509c4fce9e646b15` | 1299 |
| `work/fork/edgeops/exclude-maps.sh` | `scripts/edgeops/exclude-maps.sh` | `60849aa5f66c43e8` | 6812 |
| `work/fork/edgeops/README.md` | `scripts/edgeops/README.md` | `a3c7f4dfbab5ba92` | 2570 |
| `work/fork/edgecheck/switch.sh` | `scripts/edgecheck/switch.sh` | `39d7efeb504eded2` | 5761 |
| `work/fork/captain/deploy_gateway.sh` | `scripts/gateway/deploy_gateway.sh` | `ecc7aa14b602c9ee` | 9038 |
| `work/fork/captain/precheck.sh` | `scripts/gateway/precheck.sh` | `c0bcbbbab763a862` | 1015 |
| `work/fork/captain/state_check.sh` | `scripts/gateway/state_check.sh` | `ef0102e91a1d3c5c` | 2153 |
| `work/fork/captain/run_tests.sh` | `scripts/gateway/run_tests.sh` | `efe2d7e016530d6b` | 420 |
| `work/fork/captain/apply_model_access.py` | `scripts/model-access/apply_model_access.py` | `32d07186a849f9cd` | 14445 |
| `work/fork/captain/_cleanup_luna_access.py` | `scripts/model-access/_cleanup_luna_access.py` | `d6387b4a09e55ebc` | 16411 |
| `work/fork/captain/completion-recovery-fix-report.md` | `reports/completion-recovery-fix-report.md` | `c11511b256d4f732` | 9786 |
| `work/fork/captain/model-access-report.md` | `reports/model-access-report.md` | `cf11f422b6d778f1` | 8708 |
| `work/fork/captain/model-access-cleanup-report.md` | `reports/model-access-cleanup-report.md` | `28b4c51b1d5a83d8` | 5209 |
| `work/fork/captain/release-readiness.md` | `reports/release-readiness.md` | `7789d099895f47dd` | 14759 |
| `work/fork/captain/CHROME-RESULT.md` | `reports/CHROME-RESULT.md` | `0572bcfb13584535` | 7864 |
| `work/fork/edgecheck/report.md` | `reports/edgecheck-risk-review.md` | `00c776a60a47320d` | 7368 |
| `work/fork/captain/test-completion-recovery.mjs` | `tests/test-completion-recovery.mjs` | `39f6405808914908` | 25521 |
| `work/fork/captain/test-history-load-guard.mjs` | `tests/test-history-load-guard.mjs` | `8acc2a69ffc9237e` | 7561 |
| `work/fork/options/localModelOptions.test.cjs` | `tests/localModelOptions.test.cjs` | `43202be503f03873` | 8685 |

## 校验命令

```bash
cd docs/collab/archive/old-route
sha256sum -c MANIFEST.sha256
```
