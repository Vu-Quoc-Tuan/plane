/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import useSWR from "swr";
import { Avatar } from "@makeplane/propel/components/avatar";
import { UserOutline } from "@makeplane/propel/icons";
import type { IPMHealthAttentionItem, IPMHealthResponse } from "@plane/types";
import { cn, generateWorkItemLink, getFileURL, renderFormattedDate } from "@plane/utils";
import { useAnalytics } from "@/hooks/store/use-analytics";
import { AnalyticsService } from "@/services/analytics.service";
import AnalyticsSectionWrapper from "../analytics-section-wrapper";

const analyticsService = new AnalyticsService();

const REASON_BADGE_MAP: Record<IPMHealthAttentionItem["reason"], { label: (days: number) => string; color: string }> = {
  overdue: {
    label: (days) => (days > 0 ? `Overdue ${days}d` : "Overdue"),
    color: "#ef4444",
  },
  due_today: {
    label: () => "Due today",
    color: "#d97706",
  },
  unassigned: {
    label: () => "Unassigned",
    color: "#ea580c",
  },
  urgent: {
    label: () => "Urgent",
    color: "#dc2626",
  },
};

function getTintCardStyle(color: string, active: boolean) {
  if (!active) return undefined;
  return {
    borderColor: `color-mix(in srgb, ${color} 35%, transparent)`,
    backgroundColor: `color-mix(in srgb, ${color} 7%, transparent)`,
  };
}

function getBadgeStyle(color: string) {
  return {
    color,
    borderColor: `color-mix(in srgb, ${color} 35%, transparent)`,
    backgroundColor: `color-mix(in srgb, ${color} 12%, transparent)`,
  };
}

function PMHealthLoader({ peekView }: { peekView?: boolean }) {
  return (
    <div className="flex animate-pulse flex-col gap-5">
      <div className={cn("grid grid-cols-2 gap-3", !peekView && "lg:grid-cols-4")}>
        {[0, 1, 2, 3].map((idx) => (
          <div key={idx} className="h-24 rounded-lg border border-subtle bg-layer-1" />
        ))}
      </div>
      <div className={cn("grid grid-cols-1 gap-5", !peekView && "lg:grid-cols-2")}>
        <div className="h-44 rounded-lg border border-subtle bg-layer-1" />
        <div className="h-44 rounded-lg border border-subtle bg-layer-1" />
      </div>
    </div>
  );
}

const PMHealthSection = observer(function PMHealthSection({
  peekView,
  onClose,
}: {
  peekView?: boolean;
  onClose?: () => void;
}) {
  const params = useParams();
  const workspaceSlug = params.workspaceSlug?.toString() ?? "";
  const { selectedProjects, selectedCycle, selectedModule, isPeekView } = useAnalytics();

  const effectivePeekView = peekView ?? isPeekView;
  const singleProjectId = selectedProjects.length === 1 ? selectedProjects[0] : undefined;
  const canFetch = Boolean(workspaceSlug) && (!effectivePeekView || selectedProjects.length > 0);

  const { data, isLoading } = useSWR<IPMHealthResponse>(
    canFetch
      ? `pm-health-${workspaceSlug}-${selectedProjects.join(",")}-${selectedCycle}-${selectedModule}-${effectivePeekView}`
      : null,
    () =>
      analyticsService.getPMHealthAnalytics(
        workspaceSlug,
        {
          ...(selectedProjects.length > 0 ? { project_ids: selectedProjects.join(",") } : {}),
          ...(selectedCycle ? { cycle_id: selectedCycle } : {}),
          ...(selectedModule ? { module_id: selectedModule } : {}),
        },
        effectivePeekView
      )
  );

  if (isLoading || !data) {
    return (
      <AnalyticsSectionWrapper title="Overview">
        <PMHealthLoader peekView={effectivePeekView} />
      </AnalyticsSectionWrapper>
    );
  }

  const { summary, by_state, workload, attention_items, as_of } = data;
  const activeTotal = Math.max(0, summary.total - summary.cancelled);
  const stateDenominator = Math.max(
    1,
    by_state.reduce((acc, s) => acc + s.count, 0)
  );

  return (
    <AnalyticsSectionWrapper
      title="Overview"
      actions={<span className="text-caption-md-regular text-tertiary">As of {as_of}</span>}
    >
      <div className="flex flex-col gap-6">
        {/* 4 PM KPI cards */}
        <div className={cn("grid grid-cols-2 gap-3", !effectivePeekView && "lg:grid-cols-4")}>
          <div className="rounded-lg border border-subtle bg-surface-1 p-4">
            <div className="text-caption-md-medium text-tertiary">Progress</div>
            <div className="mt-1 text-h4-semibold" style={{ color: "#16a34a" }}>
              {summary.completion_rate}%
            </div>
            <div className="mt-1 text-caption-sm-regular text-tertiary">
              {summary.completed} / {activeTotal} done
            </div>
          </div>

          <div className="rounded-lg border border-subtle bg-surface-1 p-4">
            <div className="text-caption-md-medium text-tertiary">In progress</div>
            <div className="mt-1 text-h4-semibold text-accent-primary">{summary.in_progress}</div>
            <div className="mt-1 text-caption-sm-regular text-tertiary">{summary.not_started} not started</div>
          </div>

          <div
            className="rounded-lg border border-subtle bg-surface-1 p-4 transition-colors"
            style={getTintCardStyle("#ef4444", summary.overdue > 0)}
          >
            <div className="text-caption-md-medium text-tertiary">Overdue</div>
            <div
              className={cn("mt-1 text-h4-semibold", summary.overdue === 0 && "text-primary")}
              style={summary.overdue > 0 ? { color: "#ef4444" } : undefined}
            >
              {summary.overdue}
            </div>
            <div className="mt-1 text-caption-sm-regular text-tertiary">{summary.due_today} due today</div>
          </div>

          <div
            className="rounded-lg border border-subtle bg-surface-1 p-4 transition-colors"
            style={getTintCardStyle("#ea580c", summary.unassigned > 0)}
          >
            <div className="text-caption-md-medium text-tertiary">Unassigned</div>
            <div
              className={cn("mt-1 text-h4-semibold", summary.unassigned === 0 && "text-primary")}
              style={summary.unassigned > 0 ? { color: "#ea580c" } : undefined}
            >
              {summary.unassigned}
            </div>
            <div className="mt-1 text-caption-sm-regular text-tertiary">No assignee yet</div>
          </div>
        </div>

        {/* State Bottleneck & Team Workload */}
        <div className={cn("grid grid-cols-1 gap-5", !effectivePeekView && "lg:grid-cols-2")}>
          <div className="rounded-lg border border-subtle bg-surface-1 p-4">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-body-sm-semibold text-primary">Workflow bottleneck</h2>
              <span className="text-caption-sm-regular text-tertiary">{summary.total} items</span>
            </div>
            {by_state.length === 0 ? (
              <div className="py-6 text-center text-body-xs-regular text-tertiary">No workflow states found</div>
            ) : (
              <div className="flex flex-col gap-2.5">
                {by_state.map((st) => {
                  const pct = Math.round((st.count / stateDenominator) * 100);
                  return (
                    <div key={st.id} className={cn("flex flex-col gap-1", st.count === 0 && "opacity-55")}>
                      <div className="flex items-center justify-between text-caption-md-regular">
                        <div className="flex min-w-0 items-center gap-2">
                          <span
                            className="h-2.5 w-2.5 flex-shrink-0 rounded-full"
                            style={{ backgroundColor: st.color }}
                          />
                          <span className="truncate text-primary">{st.name}</span>
                        </div>
                        <span className="flex-shrink-0 text-secondary tabular-nums">
                          {st.count} <span className="text-tertiary">({pct}%)</span>
                        </span>
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-layer-2">
                        <div
                          className="h-full rounded-full transition-all"
                          style={{
                            width: `${st.count > 0 ? Math.max(4, pct) : 0}%`,
                            backgroundColor: st.color,
                          }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="rounded-lg border border-subtle bg-surface-1 p-4">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-body-sm-semibold text-primary">Team workload</h2>
            </div>
            {workload.length === 0 ? (
              <div className="py-6 text-center text-body-xs-regular text-tertiary">No assigned work items yet</div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-caption-md-regular">
                  <thead>
                    <tr className="border-b border-subtle text-tertiary">
                      <th className="pb-2 font-medium">Assignee</th>
                      <th className="pb-2 text-right font-medium">Not started</th>
                      <th className="pb-2 text-right font-medium">In progress</th>
                      <th className="pb-2 text-right font-medium">Overdue</th>
                      <th className="pb-2 text-right font-medium">Done</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-subtle/60">
                    {workload.map((row) => {
                      const assigneeContent = (
                        <>
                          {row.avatar_url ? (
                            <Avatar
                              alt={row.display_name}
                              fallback={row.display_name?.[0]?.toUpperCase()}
                              src={getFileURL(row.avatar_url)}
                              size="sm"
                            />
                          ) : (
                            <div className="flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full bg-layer-2 text-caption-sm-medium">
                              {row.display_name ? (
                                row.display_name[0]?.toUpperCase()
                              ) : (
                                <UserOutline width={12} height={12} />
                              )}
                            </div>
                          )}
                          <span className="truncate text-primary">{row.display_name || "Unknown"}</span>
                        </>
                      );

                      return (
                        <tr key={row.assignee_id}>
                          <td className="py-2 pr-2">
                            {singleProjectId ? (
                              <Link
                                href={`/${workspaceSlug}/projects/${singleProjectId}/views/team-work?assignee=${row.assignee_id}`}
                                onClick={() => onClose?.()}
                                className="flex min-w-0 items-center gap-2 hover:text-accent-primary hover:underline"
                              >
                                {assigneeContent}
                              </Link>
                            ) : (
                              <div className="flex min-w-0 items-center gap-2">{assigneeContent}</div>
                            )}
                          </td>
                          <td className="py-2 text-right text-secondary tabular-nums">{row.todo_count}</td>
                          <td className="py-2 text-right font-medium text-primary tabular-nums">
                            {row.in_progress_count}
                          </td>
                          <td
                            className={cn(
                              "py-2 text-right tabular-nums",
                              row.overdue_count > 0 ? "font-semibold" : "text-tertiary"
                            )}
                            style={row.overdue_count > 0 ? { color: "#ef4444" } : undefined}
                          >
                            {row.overdue_count}
                          </td>
                          <td className="py-2 text-right tabular-nums" style={{ color: "#16a34a" }}>
                            {row.completed_count}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>

        {/* Needs Attention List */}
        <div className="rounded-lg border border-subtle bg-surface-1 p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-body-sm-semibold text-primary">Needs attention</h2>
            <span className="text-caption-sm-regular text-tertiary">Top {attention_items.length} risk items</span>
          </div>
          {attention_items.length === 0 ? (
            <div className="py-4 text-center text-body-xs-regular text-tertiary">
              No overdue, due-today, unassigned, or urgent items.
            </div>
          ) : (
            <div className="divide-y divide-subtle/60">
              {attention_items.map((item) => {
                const badge = REASON_BADGE_MAP[item.reason];
                return (
                  <Link
                    key={item.id}
                    href={generateWorkItemLink({
                      workspaceSlug,
                      projectId: item.project_id,
                      issueId: item.id,
                      projectIdentifier: item.project_identifier,
                      sequenceId: item.sequence_id,
                    })}
                    onClick={() => onClose?.()}
                    className="-mx-1.5 flex flex-wrap items-center justify-between gap-2 rounded px-1.5 py-2.5 transition-colors hover:bg-layer-1/60"
                  >
                    <div className="flex min-w-0 flex-1 items-center gap-2.5">
                      <span className="font-mono flex-shrink-0 text-caption-sm-medium text-tertiary">
                        {item.project_identifier}-{item.sequence_id}
                      </span>
                      <span className="truncate text-body-xs-medium text-primary">{item.name}</span>
                    </div>
                    <div className="flex flex-shrink-0 items-center gap-2">
                      {item.state && (
                        <span className="inline-flex w-28 items-center justify-center gap-1.5 rounded border border-subtle px-2 py-0.5 text-caption-sm-regular text-secondary">
                          <span
                            className="h-2 w-2 flex-shrink-0 rounded-full"
                            style={{ backgroundColor: item.state.color }}
                          />
                          <span className="truncate">{item.state.name}</span>
                        </span>
                      )}
                      <span
                        className="inline-flex w-24 items-center justify-center rounded border px-2 py-0.5 text-caption-sm-medium"
                        style={getBadgeStyle(badge.color)}
                      >
                        {badge.label(item.days_overdue)}
                      </span>
                      {item.target_date && (
                        <span className="text-caption-sm-regular text-tertiary tabular-nums">
                          {renderFormattedDate(item.target_date)}
                        </span>
                      )}
                    </div>
                  </Link>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </AnalyticsSectionWrapper>
  );
});

export default PMHealthSection;
