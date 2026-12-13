Local test copies of the Reports event fixtures from HM-39 (`contracts/events/reports` in the
`feature/HM-39-develop-search-service` worktree, not yet merged). `v1` is what Reports emits today;
`v2` is a proposal that is not approved. Analytics tests read these copies so that the shared
contract directory is not modified by HM-40. Replace them with the shared files once HM-41
(event contract review) is merged.
