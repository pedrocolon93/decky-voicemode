import { callable } from "@decky/api";

export type Phase = "idle" | "recording" | "transcribing" | "thinking" | "speaking";
export type Provider = "local" | "lan" | "cloud";

export type Agent = "claude" | "codex" | "opencode";

export type Permission = "read" | "ask" | "edit" | "full";

export interface Turn {
  role: "user" | "assistant";
  name?: string;
  text: string;
}

export interface Option {
  id: string;
  label: string;
}

/** A question from an agent that is waiting for the user. */
export interface Approval {
  id: number;
  title: string;
  detail: string;
  password: boolean;
  problem: string;
}

export interface State {
  phase: Phase;
  error: string;
  activity: string;
  approval: Approval | null;
  history: Turn[];
  has_session: boolean;
}

export interface Config {
  target: Agent | "dictation" | "orca";
  trigger_mode: "hold" | "toggle";
  combo_enabled: boolean;
  combo_source: "deck" | "steam";
  combo: string[];
  cwd: string;
  claude_permission: Permission;
  codex_permission: Permission;
  opencode_permission: Permission;
  claude_model: string;
  codex_model: string;
  opencode_model: string;
  speak: boolean;
  cues: boolean;
  indicator: boolean;
  silence_seconds: number;
  stt_provider: Provider;
  stt_local_model: string;
  stt_lan_url: string;
  stt_cloud_url: string;
  stt_remote_model: string;
  tts_provider: Provider;
  tts_local_voice: string;
  tts_lan_url: string;
  tts_cloud_url: string;
  tts_remote_model: string;
  tts_remote_voice: string;
  orca_cli: string;
  orca_terminal: string;
  has_api_key: boolean;
}

export type ConfigPatch = Partial<Omit<Config, "has_api_key">> & { cloud_api_key?: string };
export type Problems = Record<"agent" | "stt" | "tts" | "controller", string>;

export const getState = callable<[], { config: Config; state: State }>("get_state");
export const setConfig = callable<[ConfigPatch], Config>("set_config");
export const toggle = callable("toggle");
export const cancel = callable("cancel");
export const answerApproval = callable<[number, boolean, string]>("answer_approval");
export const newSession = callable("new_session");
export const testVoice = callable("test_voice");
export const learnCombo = callable("learn_combo");
export const check = callable<[], Problems>("check");
export const steamButton = callable<[string, boolean]>("steam_button");
export const listOptions = callable<[Agent | "stt" | "tts" | "voices"], Option[]>("list_options");

export type Part = "speech" | Agent;

export interface SetupProgress {
  step: Part | "codex-sign-in" | "";
  percent: number;
  message: string;
  error: string;
  url: string;
  code: string;
}

export interface SetupStatus {
  parts: Record<Part, { installed: boolean; problem: string }>;
  progress: SetupProgress;
}

export const setupStatus = callable<[], SetupStatus>("setup_status");
export const setupInstall = callable<[Part]>("setup_install");
export const setupSignInCodex = callable("setup_sign_in_codex");
export const setupCancel = callable("setup_cancel");
