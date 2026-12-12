/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useCallback, useContext, useEffect, useLayoutEffect, useRef } from "react";
import { useParams } from "next/navigation";
import { mutate } from "swr";
// context
import { StoreContext } from "@/lib/store-context";
// services
import { getLastLocalMutationAt } from "@/services/api.service";
import type { TWorkspaceSyncState } from "@/services/workspace.service";
import { WorkspaceService } from "@/services/workspace.service";
import type { IBaseIssuesStore } from "@/store/issue/helpers/base-issues.store";

const BASE_POLL_INTERVAL_MS = 15_000;
const JITTER_MS = 3_000;
const VISIBILITY_THROTTLE_MS = 5_000;
const LOCAL_MUTATION_GRACE_MS = 2_000;
const INTERACTION_FLUSH_DELAY_MS = 300;

type TSyncBucket = keyof TWorkspaceSyncState;

const workspaceService = new WorkspaceService();

function hasLoadedBeyondFirstPage(store: Pick<IBaseIssuesStore, "groupedIssueIds" | "paginationOptions">): boolean {
  const perPage = store.paginationOptions?.perPageCount;
  const grouped = store.groupedIssueIds;
  if (!perPage || !grouped) return false;

  const exceedsPage = (value: unknown): boolean => {
    if (Array.isArray(value)) return value.length > perPage;
    if (value && typeof value === "object") {
      return Object.values(value).some(exceedsPage);
    }
    return false;
  };

  return exceedsPage(grouped);
}

function isEditingElementActive(): boolean {
  if (typeof document === "undefined") return false;
  const active = document.activeElement;
  if (!active || active === document.body) return false;

  const tagName = active.tagName;
  if (tagName === "INPUT" || tagName === "TEXTAREA" || tagName === "SELECT") return true;
  if (active instanceof HTMLElement && active.isContentEditable) return true;
  if (active.closest?.(".ProseMirror")) return true;

  return false;
}

export function useWorkspaceSync() {
  const rootStore = useContext(StoreContext);
  const params = useParams();

  const workspaceSlug = params?.workspaceSlug?.toString();
  const projectId = params?.projectId?.toString();
  const cycleId = params?.cycleId?.toString();
  const moduleId = params?.moduleId?.toString();
  const viewId = params?.viewId?.toString();
  const routeIssueId = params?.issueId?.toString();
  const workItemParam = params?.workItem?.toString();

  const peekIssue = rootStore?.issue?.issueDetail?.peekIssue;
  const browseIssueId = workItemParam
    ? rootStore?.issue?.issueDetail?.issue?.getIssueIdByIdentifier(workItemParam)
    : undefined;
  const activeIssueId = peekIssue?.issueId ?? routeIssueId ?? browseIssueId;

  const prevStampsRef = useRef<Partial<TWorkspaceSyncState>>({});
  const scopeRef = useRef<{ workspaceSlug?: string; projectId?: string; activeIssueId?: string }>({});
  const scopeEpochRef = useRef(0);
  const pendingBucketsRef = useRef<Set<TSyncBucket>>(new Set());
  const pendingRepollRef = useRef(false);
  const isActiveRef = useRef(false);
  const pointerDownRef = useRef(false);
  const inFlightRef = useRef(false);
  const lastPollAtRef = useRef(0);
  const flushTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pollSyncStateRef = useRef<(options?: { queueIfBusy?: boolean }) => Promise<void>>(async () => {});
  const flushPendingBucketsRef = useRef<(() => Promise<void>) | undefined>(undefined);

  const isUserInteracting = useCallback(() => {
    if (pointerDownRef.current) return true;
    if (rootStore?.issue?.issueDetail?.isAnyModalOpen) return true;
    if (isEditingElementActive()) return true;
    if (Date.now() - getLastLocalMutationAt() < LOCAL_MUTATION_GRACE_MS) return true;
    return false;
  }, [rootStore]);

  const flushPendingBuckets = useCallback(async (): Promise<void> => {
    if (!rootStore || !workspaceSlug) return;
    if (pendingBucketsRef.current.size === 0 || isUserInteracting()) return;

    const dirty = new Set(pendingBucketsRef.current);
    pendingBucketsRef.current.clear();

    const tasks: Promise<unknown>[] = [];
    const mutationAtStart = getLastLocalMutationAt();
    const shouldApply = () =>
      flushPendingBucketsRef.current === flushPendingBuckets && getLastLocalMutationAt() === mutationAtStart;
    const currentPeek = rootStore.issue.issueDetail.peekIssue;
    const currentBrowseIssueId = workItemParam
      ? rootStore.issue.issueDetail.issue.getIssueIdByIdentifier(workItemParam)
      : undefined;
    const currentBrowseProjectId = currentBrowseIssueId
      ? (rootStore.issue.issueDetail.issue.getIssueById(currentBrowseIssueId)?.project_id ?? undefined)
      : undefined;
    const currentIssueId = currentPeek?.issueId ?? routeIssueId ?? currentBrowseIssueId;
    const currentIssueProjectId = currentPeek?.projectId ?? projectId ?? currentBrowseProjectId;

    if (dirty.has("proj_issues") && projectId) {
      // The visible list or an issue itself can be mutated while its refresh is in flight.
      const fetchOptions = {
        silent: true,
        shouldApply,
      };
      if (cycleId) {
        const store = rootStore.issue.cycleIssues;
        if (store.paginationOptions && !hasLoadedBeyondFirstPage(store)) {
          tasks.push(
            store.fetchIssuesWithExistingPagination(workspaceSlug, projectId, undefined, cycleId, fetchOptions)
          );
        }
      } else if (moduleId) {
        const store = rootStore.issue.moduleIssues;
        if (store.paginationOptions && !hasLoadedBeyondFirstPage(store)) {
          tasks.push(
            store.fetchIssuesWithExistingPagination(workspaceSlug, projectId, undefined, moduleId, fetchOptions)
          );
        }
      } else if (viewId) {
        const store = rootStore.issue.projectViewIssues;
        if (store.paginationOptions && !hasLoadedBeyondFirstPage(store)) {
          tasks.push(
            store.fetchIssuesWithExistingPagination(workspaceSlug, projectId, viewId, undefined, fetchOptions)
          );
        }
      } else {
        const store = rootStore.issue.projectIssues;
        if (store.paginationOptions && !hasLoadedBeyondFirstPage(store)) {
          tasks.push(store.fetchIssuesWithExistingPagination(workspaceSlug, projectId, undefined, fetchOptions));
        }
      }
    }

    if (dirty.has("issue") && currentIssueId && currentIssueProjectId) {
      tasks.push(
        rootStore.issue.issueDetail.fetchIssue(workspaceSlug, currentIssueProjectId, currentIssueId, {
          silent: true,
          shouldApply,
        })
      );
    }

    if (dirty.has("proj_meta") && projectId) {
      tasks.push(rootStore.state.fetchProjectStates(workspaceSlug, projectId));
      tasks.push(rootStore.label.fetchProjectLabels(workspaceSlug, projectId));
      tasks.push(rootStore.cycle.fetchAllCycles(workspaceSlug, projectId, { silent: true }));
      tasks.push(rootStore.module.fetchModules(workspaceSlug, projectId, { silent: true }));
      tasks.push(rootStore.memberRoot.project.fetchProjectMembers(workspaceSlug, projectId));
    }

    if (dirty.has("ws_meta")) {
      tasks.push(rootStore.projectRoot.project.fetchProjects(workspaceSlug, { silent: true }));
      tasks.push(rootStore.memberRoot.workspace.fetchWorkspaceMembers(workspaceSlug));
    }

    if (dirty.has("user_notif")) {
      tasks.push(rootStore.workspaceNotification.getUnreadNotificationsCount(workspaceSlug));
      tasks.push(mutate("USER_WORKSPACE_INVITATIONS"));
    }

    if (tasks.length > 0) {
      await Promise.allSettled(tasks);
    }
  }, [cycleId, isUserInteracting, moduleId, projectId, rootStore, routeIssueId, viewId, workItemParam, workspaceSlug]);

  const pollSyncState = useCallback(
    async (options?: { queueIfBusy?: boolean }) => {
      if (!rootStore || !workspaceSlug) return;
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      if (typeof navigator !== "undefined" && navigator.onLine === false) return;
      if (inFlightRef.current) {
        if (options?.queueIfBusy) {
          pendingRepollRef.current = true;
        }
        return;
      }

      const requestEpoch = scopeEpochRef.current;
      inFlightRef.current = true;
      lastPollAtRef.current = Date.now();
      try {
        const currentPeek = rootStore.issue.issueDetail.peekIssue;
        const currentBrowseIssueId = workItemParam
          ? rootStore.issue.issueDetail.issue.getIssueIdByIdentifier(workItemParam)
          : undefined;
        const issueParam = currentPeek?.issueId ?? routeIssueId ?? currentBrowseIssueId;
        const nextStamps = await workspaceService.getSyncState(workspaceSlug, {
          ...(projectId ? { project_id: projectId } : {}),
          ...(issueParam ? { issue_id: issueParam } : {}),
        });

        // Drop stale responses if workspace/project/issue scope changed or hook unmounted mid-request.
        if (requestEpoch !== scopeEpochRef.current || !isActiveRef.current) {
          return;
        }

        const prevStamps = prevStampsRef.current;
        const buckets: TSyncBucket[] = ["ws_meta", "user_notif", "proj_issues", "proj_meta", "issue"];
        for (const bucket of buckets) {
          const nextVal = nextStamps[bucket];
          if (typeof nextVal !== "number") continue;
          const prevVal = prevStamps[bucket];
          if (prevVal === undefined) {
            prevStamps[bucket] = nextVal;
            continue;
          }
          if (nextVal > prevVal) {
            prevStamps[bucket] = nextVal;
            pendingBucketsRef.current.add(bucket);
          }
        }

        if (pendingBucketsRef.current.size > 0) {
          await flushPendingBucketsRef.current?.();
        }
      } catch {
        // Background sync fails silently and retries on next interval.
      } finally {
        inFlightRef.current = false;
        if (pendingRepollRef.current && isActiveRef.current) {
          pendingRepollRef.current = false;
          void pollSyncStateRef.current();
        }
      }
    },
    [projectId, rootStore, routeIssueId, workItemParam, workspaceSlug]
  );

  useLayoutEffect(() => {
    pollSyncStateRef.current = pollSyncState;
    flushPendingBucketsRef.current = flushPendingBuckets;
    return () => {
      flushPendingBucketsRef.current = undefined;
    };
  }, [flushPendingBuckets, pollSyncState]);

  // Reset baselines only for the scope keys that actually changed, and immediately capture
  // a baseline for newly entered project/issue scopes so subsequent edits aren't missed.
  useLayoutEffect(() => {
    const prevScope = scopeRef.current;
    const workspaceChanged = prevScope.workspaceSlug !== workspaceSlug;
    const sameWorkspace = !workspaceChanged && Boolean(workspaceSlug);
    const projectChanged = Boolean(projectId) && prevScope.projectId !== projectId;
    const issueChanged = Boolean(activeIssueId) && prevScope.activeIssueId !== activeIssueId;

    if (workspaceChanged || prevScope.projectId !== projectId || prevScope.activeIssueId !== activeIssueId) {
      scopeEpochRef.current += 1;
    }

    if (workspaceChanged) {
      prevStampsRef.current = {};
      pendingBucketsRef.current.clear();
    } else {
      if (prevScope.projectId !== projectId) {
        delete prevStampsRef.current.proj_issues;
        delete prevStampsRef.current.proj_meta;
        pendingBucketsRef.current.delete("proj_issues");
        pendingBucketsRef.current.delete("proj_meta");
      }
      if (prevScope.activeIssueId !== activeIssueId) {
        delete prevStampsRef.current.issue;
        pendingBucketsRef.current.delete("issue");
      }
    }
    scopeRef.current = { workspaceSlug, projectId, activeIssueId };

    if (sameWorkspace && (projectChanged || issueChanged)) {
      void pollSyncStateRef.current({ queueIfBusy: true });
    }
  }, [activeIssueId, projectId, workspaceSlug]);

  useEffect(() => {
    if (!rootStore || !workspaceSlug) return;

    let pollTimer: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;
    isActiveRef.current = true;

    const scheduleNext = () => {
      if (cancelled) return;
      if (pollTimer) clearTimeout(pollTimer);
      const delay = BASE_POLL_INTERVAL_MS + Math.floor(Math.random() * JITTER_MS);
      pollTimer = setTimeout(() => {
        void pollSyncStateRef.current().finally(scheduleNext);
      }, delay);
    };

    void pollSyncStateRef.current().finally(scheduleNext);

    const handleVisibilityChange = () => {
      if (document.visibilityState !== "visible") return;
      if (Date.now() - lastPollAtRef.current < VISIBILITY_THROTTLE_MS) return;
      void pollSyncStateRef.current();
    };

    const handlePointerDown = () => {
      pointerDownRef.current = true;
    };

    const scheduleDeferredFlush = () => {
      if (pendingBucketsRef.current.size === 0) return;
      if (flushTimerRef.current) clearTimeout(flushTimerRef.current);
      flushTimerRef.current = setTimeout(() => {
        flushTimerRef.current = null;
        void flushPendingBucketsRef.current?.();
      }, INTERACTION_FLUSH_DELAY_MS);
    };

    const handlePointerUp = () => {
      pointerDownRef.current = false;
      scheduleDeferredFlush();
    };

    const handleFocusOut = () => {
      scheduleDeferredFlush();
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    window.addEventListener("pointerdown", handlePointerDown, true);
    window.addEventListener("pointerup", handlePointerUp, true);
    window.addEventListener("pointercancel", handlePointerUp, true);
    document.addEventListener("focusout", handleFocusOut, true);

    return () => {
      cancelled = true;
      isActiveRef.current = false;
      pendingRepollRef.current = false;
      if (pollTimer) clearTimeout(pollTimer);
      if (flushTimerRef.current) {
        clearTimeout(flushTimerRef.current);
        flushTimerRef.current = null;
      }
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      window.removeEventListener("pointerdown", handlePointerDown, true);
      window.removeEventListener("pointerup", handlePointerUp, true);
      window.removeEventListener("pointercancel", handlePointerUp, true);
      document.removeEventListener("focusout", handleFocusOut, true);
    };
  }, [rootStore, workspaceSlug]);
}
