import { ExperimentOutStatus, type ListProjectExperimentsParams } from "api-client";
import { normalizedText } from "@/shared/lib/text-limit";
import { isCanonicalUuid } from "@/shared/lib/uuid";

export function projectPath(orgId: string, projectId: string): string {
  return `/orgs/${orgId}/projects/${projectId}`;
}

export function projectExperimentsPath(orgId: string, projectId: string): string {
  return `${projectPath(orgId, projectId)}/experiments`;
}

export function historyParams(search: URLSearchParams): ListProjectExperimentsParams {
  const params: ListProjectExperimentsParams = {};
  const dataset = search.get("dataset_id");
  const status = search.get("status");
  const q = normalizedText(search.get("q") ?? "");
  if (isCanonicalUuid(dataset ?? undefined)) params.dataset_id = dataset ?? undefined;
  if (status !== null && Object.hasOwn(ExperimentOutStatus, status)) {
    params.status = status as ExperimentOutStatus;
  }
  if (q !== "") params.q = q;
  for (const key of ["after", "before"] as const) {
    const cursor = search.get(key);
    if (cursor !== null) params[key] = cursor;
  }
  return params;
}

export function historySearch(params: ListProjectExperimentsParams): string {
  const search = new URLSearchParams();
  for (const key of ["status", "dataset_id", "q", "after", "before"] as const) {
    const value = params[key];
    if (value) search.set(key, value);
  }
  return search.size ? `?${search.toString()}` : "";
}

export function historyReturn(state: unknown, orgId: string, projectId: string): string {
  const path = projectExperimentsPath(orgId, projectId);
  if (typeof state !== "object" || state === null) return path;
  const { historyOrg, historyProject, historyQuery } = state as Record<string, unknown>;
  if (historyOrg !== orgId || historyProject !== projectId || typeof historyQuery !== "string") {
    return path;
  }
  const params = historyParams(new URLSearchParams(historyQuery));
  if (
    (params.after && params.before) ||
    [params.after, params.before].some((value) => value && !/^[A-Za-z0-9_-]{1,256}$/.test(value))
  ) {
    return path;
  }
  return path + historySearch(params);
}
