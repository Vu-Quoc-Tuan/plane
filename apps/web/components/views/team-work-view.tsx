/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { observer } from "mobx-react";
import { useParams } from "next/navigation";
import { useSearchParams } from "react-router";
import { CalendarOutline, MembersOutline } from "@makeplane/propel/icons";
import type { IIssueDisplayFilterOptions, IProjectView, TWorkItemFilterExpression } from "@plane/types";
import { EIssueLayoutTypes, EIssuesStoreType } from "@plane/types";
import { cn } from "@plane/utils";
import { ProjectViewCalendarLayout } from "@/components/issues/issue-layouts/calendar/roots/project-view-root";
import { BaseGanttRoot } from "@/components/issues/issue-layouts/gantt";
import { ProjectViewKanBanLayout } from "@/components/issues/issue-layouts/kanban/roots/project-view-root";
import { ProjectViewListLayout } from "@/components/issues/issue-layouts/list/roots/project-view-root";
import { ProjectViewSpreadsheetLayout } from "@/components/issues/issue-layouts/spreadsheet/roots/project-view-root";
import { IssuePeekOverview } from "@/components/issues/peek-overview";
import { useIssues } from "@/hooks/store/use-issues";
import { useMember } from "@/hooks/store/use-member";
import { IssuesStoreContext } from "@/hooks/use-issue-layout-store";

export const TEAM_WORK_VIEW_ID = "team-work";

export function buildTeamWorkRichFilters(selectedAssignee: string, todayOnly: boolean): TWorkItemFilterExpression {
  const parts: Record<string, string>[] = [];
  if (selectedAssignee !== "all") {
    parts.push({ assignee_id__exact: selectedAssignee });
  }
  if (todayOnly) {
    parts.push({ schedule__exact: "active_today" });
  }
  if (parts.length === 0) return {};
  if (parts.length === 1) return parts[0] as TWorkItemFilterExpression;
  return { and: parts } as TWorkItemFilterExpression;
}

function useTeamWorkFilterState(options?: { loadMembers?: boolean }) {
  const loadMembers = options?.loadMembers ?? false;
  const { workspaceSlug: rawWs, projectId: rawProjectId } = useParams();
  const workspaceSlug = rawWs?.toString() ?? "";
  const projectId = rawProjectId?.toString() ?? "";

  const [searchParams, setSearchParams] = useSearchParams();
  const selectedAssignee = searchParams.get("assignee") || "all";
  const todayOnly = searchParams.get("today") === "1";

  const {
    getUserDetails,
    project: { getProjectMemberIds, fetchProjectMembers },
  } = useMember();

  const memberIds = loadMembers && projectId ? getProjectMemberIds(projectId, false) : null;

  useEffect(() => {
    if (loadMembers && workspaceSlug && projectId && memberIds === null) {
      fetchProjectMembers(workspaceSlug, projectId).catch(() => {});
    }
  }, [loadMembers, workspaceSlug, projectId, memberIds, fetchProjectMembers]);

  const members = useMemo(() => {
    if (!loadMembers) return [];
    const ids = new Set(memberIds ?? []);
    if (selectedAssignee !== "all") ids.add(selectedAssignee);
    const list = Array.from(ids)
      .map((id) => getUserDetails(id))
      .filter((u): u is NonNullable<typeof u> => Boolean(u));
    return [...list].sort((a, b) => (a.display_name || "").localeCompare(b.display_name || ""));
  }, [loadMembers, memberIds, selectedAssignee, getUserDetails]);

  const updateParams = (nextAssignee: string, nextToday: boolean) => {
    const next = new URLSearchParams(searchParams);
    if (nextAssignee && nextAssignee !== "all") next.set("assignee", nextAssignee);
    else next.delete("assignee");

    if (nextToday) next.set("today", "1");
    else next.delete("today");

    setSearchParams(next, { replace: true });
  };

  return {
    workspaceSlug,
    projectId,
    selectedAssignee,
    todayOnly,
    members,
    updateParams,
  };
}

export const TeamWorkHeaderControls = observer(function TeamWorkHeaderControls() {
  const { selectedAssignee, todayOnly, members, updateParams } = useTeamWorkFilterState({ loadMembers: true });

  return (
    <div className="flex items-center gap-2">
      <div className="flex items-center gap-1.5">
        <MembersOutline className="h-3.5 w-3.5 text-tertiary" />
        <select
          aria-label="Filter by member"
          value={selectedAssignee}
          onChange={(e) => updateParams(e.target.value, todayOnly)}
          className="h-7 rounded border border-subtle bg-surface-1 px-2 text-caption-md-medium text-primary outline-none focus:border-accent-strong"
        >
          <option value="all">All members</option>
          {members.map((member) => (
            <option key={member.id} value={member.id}>
              {member.display_name || member.email}
            </option>
          ))}
        </select>
      </div>

      <button
        type="button"
        onClick={() => updateParams(selectedAssignee, !todayOnly)}
        aria-pressed={todayOnly}
        className={cn(
          "inline-flex h-7 items-center gap-1.5 rounded border px-2.5 text-caption-md-medium transition-colors",
          todayOnly
            ? "border-accent-strong text-accent-primary"
            : "border-subtle bg-surface-1 text-secondary hover:text-primary"
        )}
        style={todayOnly ? { backgroundColor: "color-mix(in srgb, currentColor 10%, transparent)" } : undefined}
      >
        <CalendarOutline className="h-3.5 w-3.5" />
        <span>Today</span>
      </button>
    </div>
  );
});

export const TeamWorkLayoutRoot = observer(function TeamWorkLayoutRoot() {
  const { workspaceSlug, projectId, selectedAssignee, todayOnly } = useTeamWorkFilterState();
  const { issuesFilter } = useIssues(EIssuesStoreType.PROJECT_VIEW);

  const initKeyRef = useRef<string | null>(null);
  const lastFilterRef = useRef<string>("");
  const lastAssigneeRef = useRef<string>(selectedAssignee);
  const [readyProjectKey, setReadyProjectKey] = useState<string | null>(null);

  const richFilters = useMemo(
    () => buildTeamWorkRichFilters(selectedAssignee, todayOnly),
    [selectedAssignee, todayOnly]
  );
  const filterKey = JSON.stringify(richFilters);
  const projectKey = workspaceSlug && projectId ? `${workspaceSlug}:${projectId}` : null;

  useEffect(() => {
    if (!issuesFilter || !workspaceSlug || !projectId || !projectKey) return;

    if (initKeyRef.current !== projectKey) {
      const syntheticView = {
        id: TEAM_WORK_VIEW_ID,
        name: "Team Work",
        rich_filters: richFilters,
        display_filters: {
          layout: EIssueLayoutTypes.LIST,
          group_by: selectedAssignee === "all" ? "assignees" : null,
          order_by: "target_date",
        },
        display_properties: {},
      } as unknown as IProjectView;
      issuesFilter.mutateFilters(workspaceSlug, TEAM_WORK_VIEW_ID, syntheticView);
      initKeyRef.current = projectKey;
      lastFilterRef.current = filterKey;
      lastAssigneeRef.current = selectedAssignee;
      setReadyProjectKey(projectKey);
      return;
    }

    if (lastFilterRef.current !== filterKey) {
      const assigneeChanged = lastAssigneeRef.current !== selectedAssignee;
      lastFilterRef.current = filterKey;
      lastAssigneeRef.current = selectedAssignee;

      const currentFilters = issuesFilter.getIssueFilters(TEAM_WORK_VIEW_ID);
      const currentDisplayFilters = currentFilters?.displayFilters;
      const isListLayout = currentDisplayFilters?.layout === EIssueLayoutTypes.LIST;
      let nextGroupBy: IIssueDisplayFilterOptions["group_by"] | undefined;
      if (assigneeChanged && isListLayout) {
        if (selectedAssignee !== "all" && currentDisplayFilters?.group_by === "assignees") {
          nextGroupBy = null;
        } else if (selectedAssignee === "all" && !currentDisplayFilters?.group_by) {
          nextGroupBy = "assignees";
        }
      }

      if (nextGroupBy !== undefined) {
        const updatedView = {
          id: TEAM_WORK_VIEW_ID,
          name: "Team Work",
          rich_filters: richFilters,
          display_filters: {
            ...currentDisplayFilters,
            group_by: nextGroupBy,
          },
          display_properties: currentFilters?.displayProperties ?? {},
        } as unknown as IProjectView;
        issuesFilter.mutateFilters(workspaceSlug, TEAM_WORK_VIEW_ID, updatedView);
        return;
      }

      issuesFilter.updateFilterExpression(workspaceSlug, projectId, TEAM_WORK_VIEW_ID, richFilters);
    }
  }, [issuesFilter, workspaceSlug, projectId, projectKey, richFilters, filterKey, selectedAssignee]);

  const workItemFilters = issuesFilter?.getIssueFilters(TEAM_WORK_VIEW_ID);
  const activeLayout = workItemFilters?.displayFilters?.layout;

  if (!workspaceSlug || !projectId || !workItemFilters || readyProjectKey !== projectKey) return null;

  return (
    <IssuesStoreContext.Provider value={EIssuesStoreType.PROJECT_VIEW}>
      <div key={projectKey} className="relative flex h-full w-full flex-col overflow-hidden">
        <div className="relative h-full w-full overflow-auto">
          {activeLayout === EIssueLayoutTypes.LIST && <ProjectViewListLayout />}
          {activeLayout === EIssueLayoutTypes.KANBAN && <ProjectViewKanBanLayout />}
          {activeLayout === EIssueLayoutTypes.CALENDAR && <ProjectViewCalendarLayout />}
          {activeLayout === EIssueLayoutTypes.GANTT && <BaseGanttRoot viewId={TEAM_WORK_VIEW_ID} />}
          {activeLayout === EIssueLayoutTypes.SPREADSHEET && <ProjectViewSpreadsheetLayout />}
          <IssuePeekOverview />
        </div>
      </div>
    </IssuesStoreContext.Provider>
  );
});
