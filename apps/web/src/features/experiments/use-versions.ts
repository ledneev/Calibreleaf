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
import { hasLiteralOpenBraces, templateVariables } from "./template";
import { REQUEST_TIMEOUT_MS, uncertain } from "./use-run";

const PAGE = 8;
export function versionLabel(version: Pick<VersionMetadata, "name" | "version" | "id">) {
  return version.name + " · v" + String(version.version) + " · " + version.id.slice(0, 8);
}

function sameFields(a: string[], b: string[]) {
  return a.length === b.length && a.every((name, i) => name === b[i]);
}

function inspect(
  version: { user_template: string; variables: string[] },
  draft = version.user_template,
) {
  const fields = templateVariables(version.user_template);
  return {
    literal: hasLiteralOpenBraces(version.user_template),
    // A quick run was checked against the draft, before it had a version ID.
    variables:
      draft === version.user_template && sameFields(fields, version.variables) ? fields : null,
  };
}

function status(item: VersionMetadata, text?: ReturnType<typeof inspect>) {
  // Older servers omit the flag. Only explicit Open or a save supplies the full text.
  const flag = item.has_literal_open_braces;
  const known = typeof flag === "boolean";
  if (text) {
    if (
      (known && flag !== text.literal) ||
      !text.variables ||
      !sameFields(item.variables, text.variables)
    )
      return "conflict";
    return text.literal;
  }
  return known ? flag : "unknown";
}

export function useVersions(projectId: string, changed: (editorOnly?: boolean) => void) {
  const { id: orgId } = useOrg();
  const request = useOrgRequest();
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const list = useListPromptVersions(orgId, projectId, { limit: PAGE, offset });
  const [picked, setSelected] = useState<VersionMetadata[]>([]);
  const [inspected, setInspected] = useState(new Map<string, ReturnType<typeof inspect>>());
  // Keep the selection across pages. Reconcile before rendering a launch button, even
  // on a background refresh, without replacing an editor draft or losing a known flag.
  const selected = picked.map((item) => {
    const current = list.data?.items.find((row) => row.id === item.id);
    if (!current) return item;
    if (
      typeof current.has_literal_open_braces === "boolean" ||
      typeof item.has_literal_open_braces !== "boolean"
    )
      return current;
    return sameFields(item.variables, current.variables)
      ? item
      : { ...current, has_literal_open_braces: item.has_literal_open_braces };
  });
  if (selected.some((item, i) => item !== picked[i])) setSelected(selected);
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
    if (!automatic) changed(action === "open");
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
        const fields = inspect(detail.version);
        setInspected((previous) => new Map(previous).set(item.id, fields));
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
      const fields = inspect(saved.version, template);
      const added: VersionMetadata = {
        id: saved.version.id,
        prompt_id: saved.id,
        name: saved.name,
        version: saved.version.version,
        latest_version: saved.version.version,
        created_at: saved.version.created_at,
        variables: saved.version.variables,
        has_literal_open_braces: fields.literal,
        can_append: true,
      };
      setInspected((previous) => new Map(previous).set(added.id, fields));
      setSource(added);
      setSelected((previous) => (automatic ? [added] : [...previous, added]));
      setQuick(automatic);
      setDirty(false);
      setOffset(0);
      refresh();
      return status(added, fields) === "conflict" ? null : added.id;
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
    status: (item: VersionMetadata) => status(item, inspected.get(item.id)),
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

type Versions = ReturnType<typeof useVersions>;

export function launchInputs(versions: Versions, quotedIds?: string[]) {
  if (!quotedIds && versions.needsSave && versions.canQuick) {
    if (!versions.template) return [];
    return [
      {
        id: "draft",
        label: "New prompt",
        variables: templateVariables(versions.template),
        status: hasLiteralOpenBraces(versions.template),
      },
    ];
  }
  const ids = quotedIds ?? versions.selected.map((v) => v.id);
  return ids.map((id) => {
    const item = versions.selected.find((v) => v.id === id);
    return {
      id,
      label: item ? versionLabel(item) : id,
      variables: item?.variables,
      status: item ? versions.status(item) : ("unknown" as const),
    };
  });
}
