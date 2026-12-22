import { useQueryClient } from "@tanstack/react-query";
import {
  ApiError,
  appendPromptVersion,
  createPrompt,
  getGetOrganizationQueryKey,
  getListPromptVersionsQueryKey,
  getPromptVersion,
  useListPromptVersions,
  type VersionMetadata,
} from "api-client";
import { useRef, useState } from "react";
import { errorMessage } from "@/shared/api/errors";
import { useOrg } from "@/shared/org/org-context";
import { useOrgRequest } from "@/shared/org/use-org-request";
import { hasLiteralOpenBraces } from "./template";
import { REQUEST_TIMEOUT_MS, uncertain } from "./use-run";

const PAGE = 8;
export function versionLabel(version: Pick<VersionMetadata, "name" | "version" | "id">) {
  return version.name + " · v" + String(version.version) + " · " + version.id.slice(0, 8);
}

export function useVersions(projectId: string, changed: () => void) {
  const { id: orgId } = useOrg();
  const request = useOrgRequest();
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const list = useListPromptVersions(orgId, projectId, { limit: PAGE, offset });
  const [selected, setSelected] = useState<VersionMetadata[]>([]);
  const [source, setSource] = useState<VersionMetadata | null>(null);
  const [template, setTemplate] = useState("");
  const [system, setSystem] = useState("");
  const [dirty, setDirty] = useState(false);
  const [quick, setQuick] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [ambiguous, setAmbiguous] = useState(false);
  const flight = useRef(false);
  const editor = useRef<HTMLTextAreaElement>(null);
  const refresh = () => {
    void cache.invalidateQueries({ queryKey: getListPromptVersionsQueryKey(orgId, projectId) });
  };
  const change = () => {
    if (!ambiguous) setProblem(null);
    changed();
  };
  const edit = (field: "system" | "template", value: string) => {
    change();
    if (field === "system") setSystem(value);
    else setTemplate(value);
    if (quick) setSelected([]);
    setDirty(true);
  };
  const toggle = (item: VersionMetadata) => {
    change();
    const items = selected.some((v) => v.id === item.id)
      ? selected.filter((v) => v.id !== item.id)
      : [...selected, item];
    setSelected(items);
    setQuick(!source && items.length === 0);
  };
  const reset = () => {
    changed();
    setProblem(null);
    setSource(null);
    setSystem("");
    setTemplate("");
    setDirty(false);
    setAmbiguous(false);
    setQuick(selected.length === 0);
  };
  const access = async (
    action: "create" | "append" | "open",
    name: string,
    item?: VersionMetadata,
    automatic = false,
  ) => {
    if (flight.current) return null;
    const scope = request();
    if (!scope.current()) return null;
    flight.current = true;
    setBusy(item?.id ?? action);
    setProblem(null);
    if (!automatic) changed();
    const options = {
      signal: AbortSignal.any([scope.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]),
      retryCsrf: false as const,
    };
    try {
      if (action === "open" && item) {
        const detail = await getPromptVersion(orgId, projectId, item.id, options);
        if (
          !scope.current() ||
          detail.version.id !== item.id ||
          detail.id !== item.prompt_id ||
          detail.project_id !== projectId
        )
          return null;
        setSource(item);
        setTemplate(detail.version.user_template);
        setSystem(detail.version.system);
        setQuick(false);
        setDirty(false);
        setAmbiguous(false);
        return null;
      }
      const text = { system, user_template: template };
      const saved =
        action === "append" && source
          ? await appendPromptVersion(
              orgId,
              projectId,
              source.prompt_id,
              { ...text, expected_version: source.latest_version },
              options,
            )
          : await createPrompt(orgId, projectId, { name, ...text }, options);
      if (!scope.current()) return null;
      const added: VersionMetadata = {
        id: saved.version.id,
        prompt_id: saved.id,
        name: saved.name,
        version: saved.version.version,
        latest_version: saved.version.version,
        created_at: saved.version.created_at,
        variables: saved.version.variables,
        has_literal_open_braces: hasLiteralOpenBraces(saved.version.user_template),
        can_append: true,
      };
      setSource(added);
      setSelected(automatic ? [added] : [...selected, added]);
      setQuick(automatic);
      setDirty(false);
      setOffset(0);
      refresh();
      return added.id;
    } catch (error) {
      if (!scope.current()) return null;
      if (error instanceof ApiError && (error.status === 403 || error.status === 404))
        void cache.invalidateQueries({ queryKey: getGetOrganizationQueryKey(orgId) });
      if (action !== "open" && uncertain(error)) {
        setAmbiguous(true);
        setOffset(0);
        setProblem(
          "The save was not confirmed. Check the refreshed versions, then open a version or clear the editor before saving again.",
        );
      } else {
        setProblem(
          error instanceof ApiError && error.code === "conflict"
            ? "A newer version exists. Open the latest version or save a separate prompt."
            : errorMessage(error),
        );
      }
      refresh();
      return null;
    } finally {
      flight.current = false;
      if (scope.current()) setBusy(null);
    }
  };
  const needsSave = dirty || (!source && selected.length === 0);
  const canQuick = quick && !ambiguous;
  return {
    editor,
    list,
    offset,
    previous: () => {
      setOffset(offset - PAGE);
    },
    next: () => {
      setOffset(offset + PAGE);
    },
    selected,
    source,
    template,
    system,
    dirty,
    busy,
    problem,
    ambiguous,
    needsSave,
    canQuick,
    edit,
    toggle,
    reset,
    open: (item: VersionMetadata) => void access("open", "", item),
    save: (name: string, append: boolean) => void access(append ? "append" : "create", name),
    ids: async (name: string) => {
      if (!needsSave) return selected.map((v) => v.id);
      if (!canQuick) return null;
      const id = await access("create", name, undefined, true);
      return id ? [id] : null;
    },
  };
}
