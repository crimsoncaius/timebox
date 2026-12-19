# Default new activity drafts to an editable Task Type

This amends ADR 0033 for Web and Android creation and ADR 0008 for path creation in unsaved drafts. Existing assignments, linked copies under ADR 0005 and reviewed Assistant proposals retain their previous boundaries.

After a short pause, send the activity name to the recommendation endpoint with `automatic: true`. Show the returned existing ID or proposed path in the field, mark inferred results, label proposals New and offer alternatives as ordinary selections. Only the latest matching name and catalog can populate a draft. Choosing a type or clearing it ends automatic mode. The existing path search remains available.

On create, omission requests inference, an ID selects an existing type and explicit null leaves the activity unclassified. Blocks store the neutral type. An explicit `task_type_path` stages manual path creation in the activity transaction. Omission on update preserves the assignment. A preview never creates a path or changes an assignment.

Save uses a recent matching planner, name and catalog preview when available. The bounded cache is local to a server process for five minutes. On a miss, spelling is resolved locally and provider work can run after commit. Deferred assignments recheck the record, catalog, links, name and manual changes. Tracking also checks the journal cursor. A failed or interrupted job may leave the record unclassified. Plan Now keeps the pair linked and uses only results available at commit.

## Integration

Apply migration `053_type_inference` once. This branch incorporates the shared inference service and migration from the in-progress `t3/agent-task-type-inference` worktree. Reconcile that service when combining branches. Keep its agent authorization, preference and clarification handling, and this branch's preview, transactional path support and Web/Android save hooks. The provider choice can carry a new path in addition to an existing ID or abstention. Agent writes remain outside this branch's automatic UI path. No client runs a classifier.
