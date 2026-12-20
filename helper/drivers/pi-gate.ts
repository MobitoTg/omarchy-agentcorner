// Approval gate for the agentcorner Pi driver. Loaded with `-e`; the driver refuses to start without it.
// Everything that can change something needs a yes from the panel, and any doubt is a no.
// Reading tools run freely inside the attached folder; outside it, or on a secret file, they ask too.
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

const READERS = new Set(["read", "ls", "grep", "find"]);
const CAP = 100000;     // far above what the panel will show; the service refuses long requests itself

// The same list as secrets.json.
const SECRET_NAME = new RegExp("^(\\.env\\..*|.*\\.(env|pem|key|ppk|p12|pfx|kdbx|jks|keystore)|id_(rsa|dsa|ecdsa|ed25519).*"
  + "|\\.netrc|\\.pgpass|\\.my\\.cnf|\\.authinfo|\\.git-credentials|\\.npmrc|\\.yarnrc\\.yml|\\.pypirc|\\.vault-token"
  + "|\\.?credentials\\.json|auth\\.json|\\.claude\\.json|cookies\\.sqlite|logins\\.json|key4\\.db|cookies|login data)$", "i");
const SECRET_DIRS = [".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".mozilla", ".thunderbird",
  ".config/gh", ".config/gcloud", ".config/op", ".config/rclone", ".config/google-chrome", ".config/chromium",
  ".config/BraveSoftware", ".config/microsoft-edge", ".config/vivaldi", ".local/share/keyrings"];

function lines(s: string): number {
  return s === "" ? 0 : s.split("\n").length - (s.endsWith("\n") ? 1 : 0);
}

// Full text of what will happen; never shortened (the service refuses what is too long to show).
function summary(tool: string, input: any, cwd: string): string {
  if (!input || typeof input !== "object") return "";
  const p = input.path ?? input.file_path;
  const parts: string[] = [];
  if (input.command !== undefined) parts.push(String(input.command));
  else if (input.url !== undefined) parts.push(String(input.url));
  else if (p !== undefined) parts.push(resolve(p, cwd) ?? String(p));  // the full path, not the one the model typed
  if (typeof input.content === "string") {
    parts.push(`Writes ${lines(input.content)} lines, ${input.content.length} characters`);
  } else if (Array.isArray(input.edits)) {
    parts.push(`${input.edits.length} edit${input.edits.length === 1 ? "" : "s"}`);
  } else if (typeof input.newText === "string") {
    parts.push(`Replaces with ${lines(input.newText)} lines, ${input.newText.length} characters`);
  }
  // Every other field, with its name, so nothing the agent asked for (a timeout, a background run) is left out.
  const known = new Set(["command", "url", "path", "file_path", "content", "edits", "newText", "oldText"]);
  for (const k of Object.keys(input)) {
    const v = input[k];
    if (known.has(k) || v === null || v === undefined || v === "" ) continue;
    parts.push(`${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`);
  }
  return parts.join("\n").slice(0, CAP);
}

// Real location of a path: ~ expanded, symlinks and .. resolved. A missing path is checked through
// its nearest existing parent. null means we could not tell.
function resolve(raw: any, cwd: string): string | null {
  try {
    let p = raw === undefined || raw === null || raw === "" ? "." : String(raw);
    if (p.startsWith("@")) p = p.slice(1);
    if (p === "~") p = os.homedir();
    else if (p.startsWith("~/")) p = path.join(os.homedir(), p.slice(2));
    p = path.resolve(cwd, p);
    const rest: string[] = [];
    for (;;) {
      try {
        return path.join(fs.realpathSync(p), ...rest.reverse());
      } catch (e: any) {
        if (e?.code !== "ENOENT") return null;
        const up = path.dirname(p);
        if (up === p) return null;
        rest.push(path.basename(p));
        p = up;
      }
    }
  } catch (_e) {
    return null;
  }
}

function inside(child: string, parent: string): boolean {
  const r = path.relative(parent, child);
  return r === "" || (!r.startsWith("..") && !path.isAbsolute(r));
}

function secret(real: string): boolean {
  return SECRET_NAME.test(path.basename(real)) || SECRET_DIRS.some((d) => (real + "/").includes("/" + d + "/"));
}

// Why a read needs asking, or null when it may run freely.
function readConcern(input: any, ctx: any): string | null {
  const base = resolve(ctx.cwd || process.cwd(), ctx.cwd || process.cwd());
  const real = resolve(input?.path ?? input?.file_path, ctx.cwd || process.cwd());
  if (base === null || real === null) return "Could not tell where this reads";
  if (!inside(real, base)) return "Reads outside the folder";
  if (secret(real)) return "Reads a file that may hold secrets";
  return null;
}

export default function (pi: any) {
  // The driver waits for this line before it says it is ready.
  pi.on("session_start", async (_event: any, ctx: any) => {
    ctx.ui.notify("agentcorner-gate:1");
  });

  pi.on("tool_call", async (event: any, ctx: any) => {
    let text: string;
    let label = "";
    if (READERS.has(event.toolName)) {
      let why: string | null;
      try {
        why = readConcern(event.input, ctx);
      } catch (_e) {
        why = "Could not tell where this reads";
      }
      if (why === null) return undefined;
      const real = resolve(event.input?.path ?? event.input?.file_path, ctx.cwd || process.cwd());
      text = `${why}\n${real ?? String(event.input?.path ?? "")}`;
      label = String(event.input?.path ?? "").slice(0, 100);
    } else {
      text = summary(event.toolName, event.input, ctx.cwd || process.cwd());
      label = String(event.input?.path ?? event.input?.file_path ?? "").slice(0, 100);
    }
    try {
      if (!ctx.hasUI) return { block: true, reason: "No way to ask, so not allowed" };
      // The tool call id (and a short label) ride in the title so the driver can tell which step a "no" belongs to.
      const ok = await ctx.ui.confirm(`${event.toolName}\t${event.toolCallId}\t${label}`, text);
      if (ok === true) return undefined;
    } catch (_e) {
      // fall through to block
    }
    return { block: true, reason: "The user did not allow this" };
  });
}
