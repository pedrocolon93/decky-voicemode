import {
  ButtonItem, ConfirmModal, DropdownItem, Field, PanelSection, PanelSectionRow, SliderField,
  TextField, ToggleField, showModal, staticClasses,
} from "@decky/ui";
import {
  FileSelectionType, addEventListener, definePlugin, openFilePicker, removeEventListener, toaster,
} from "@decky/api";
import { useEffect, useState } from "react";
import { FaMicrophone } from "react-icons/fa";
import {
  Agent, Approval, Config, ConfigPatch, Permission, Problems, Provider, State, cancel, check, getState, learnCombo, newSession,
  setConfig, testVoice, toggle,
} from "./backend";
import { ApprovalModal } from "./ApprovalModal";
import { Conversation } from "./Conversation";
import { PHASES, hideIndicator, updateIndicator } from "./indicator";
import { OptionPicker } from "./OptionPicker";
import { SetupModal } from "./SetupModal";
import { setSteamInput } from "./steamInput";

const AGENTS: Record<Agent, string> = { claude: "Claude", codex: "Codex", opencode: "OpenCode" };

const PROVIDERS: { data: Provider; label: string }[] = [
  { data: "local", label: "This Deck" },
  { data: "lan", label: "Computer on my network" },
  { data: "cloud", label: "Cloud" },
];

let showProgress = true;

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const showError = (e: unknown) => {
  toaster.toast({ title: "VoiceMode", body: message(e) });
};

const openApproval = (approval: Approval) => showModal(<ApprovalModal approval={approval} onError={showError} />);

function EditModal(props: {
  title: string; value: string; password?: boolean; description?: string;
  save: (value: string) => Promise<void>; closeModal?: () => void;
}) {
  const [value, setValue] = useState(props.value);
  return (
    <ConfirmModal
      strTitle={props.title}
      strOKButtonText="Save"
      onOK={() => props.save(value).then(props.closeModal, showError)}
      onCancel={props.closeModal}
      closeModal={props.closeModal}
    >
      <TextField
        label={props.description}
        value={value}
        bIsPassword={props.password}
        onChange={(e) => setValue(e.target.value)}
      />
    </ConfirmModal>
  );
}

function Status({ problems }: { problems: Problems | null }) {
  if (!problems) return null;
  const found = Object.values(problems).filter(Boolean);
  if (!found.length) return <Field label="Everything is ready" bottomSeparator="none" />;
  return (
    <>
      {found.map((text) => (
        <Field key={text} description={text} label="Needs attention" bottomSeparator="none" />
      ))}
    </>
  );
}

function Content() {
  const [config, updateConfig] = useState<Config | null>(null);
  const [state, setState] = useState<State | null>(null);
  const [learning, setLearning] = useState(false);
  const [problems, setProblems] = useState<Problems | null>(null);

  useEffect(() => {
    let open = true;
    getState().then((r) => {
      if (!open) return;
      updateConfig(r.config);
      setState((current) => current ?? r.state);
    }, showError);
    check().then((p) => open && setProblems(p), showError);
    const onState = addEventListener<[State]>("voicemode_state", setState);
    const onLearned = addEventListener<[string[], string]>("voicemode_learned", (combo, error) => {
      setLearning(false);
      updateConfig((c) => c && { ...c, combo });
      if (error) showError(error);
    });
    return () => {
      open = false;
      removeEventListener("voicemode_state", onState);
      removeEventListener("voicemode_learned", onLearned);
    };
  }, []);

  if (!config || !state) return null;

  const save = async (patch: ConfigPatch) => {
    const saved = await setConfig(patch);
    updateConfig(saved);
    showProgress = saved.indicator;
    setSteamInput(saved.combo_enabled && saved.combo_source === "steam");
  };
  const set = (patch: ConfigPatch) => void save(patch).catch(showError);
  // Play a sample straight away, so voices can be compared by ear.
  const setVoice = (patch: ConfigPatch) => void save(patch).then(testVoice).catch(showError);
  const edit = (title: string, key: keyof ConfigPatch, description?: string, password = false) =>
    showModal(
      <EditModal
        title={title}
        description={description}
        password={password}
        value={password ? "" : String((config as any)[key] ?? "")}
        save={(value) => save({ [key]: value })}
      />,
    );
  const row = (label: string, key: keyof ConfigPatch, description?: string) => (
    <PanelSectionRow>
      <ButtonItem
        layout="below"
        label={label}
        description={String((config as any)[key] || "Not set")}
        onClick={() => edit(label, key, description)}
      >
        Change
      </ButtonItem>
    </PanelSectionRow>
  );
  const runCheck = () => {
    setProblems(null);
    check().then(setProblems, showError);
  };
  const pickFolder = async () => {
    try {
      const picked = await openFilePicker(FileSelectionType.FOLDER, "/home/deck", false, true);
      await save({ cwd: picked.realpath });
    } catch (e) {
      // Closing the picker also rejects, with nothing worth showing.
      if (e instanceof Error) showError(e);
    }
  };
  const setPermission = (agent: Agent, level: Permission) => {
    const permission: ConfigPatch = { [`${agent}_permission`]: level };
    if (level !== "full") return set(permission);
    showModal(
      <ConfirmModal
        strTitle={`Give ${AGENTS[agent]} full access?`}
        strDescription="It will run any command, change any of your files, and act in connected accounts, such as email, without asking. Only admin commands still ask you. It goes by what it thinks you said."
        strOKButtonText="Allow full access"
        bDestructiveWarning
        onOK={() => set(permission)}
        onCancel={() => updateConfig({ ...config })}
      />,
    );
  };

  const agent = config.target in AGENTS ? (config.target as Agent) : null;
  const busy = state.phase !== "idle";
  const cloud = config.stt_provider === "cloud" || config.tts_provider === "cloud";

  return (
    <>
      <PanelSection>
        <PanelSectionRow>
          <Field
            label={state.approval ? "Waiting for your OK" : state.phase === "thinking" && state.activity ? state.activity : PHASES[state.phase]}
            description={state.error || undefined}
            bottomSeparator="none"
          />
        </PanelSectionRow>
        {state.approval && (
          <PanelSectionRow>
            <ButtonItem layout="below" label={state.approval.title} onClick={() => openApproval(state.approval!)}>
              Review and answer
            </ButtonItem>
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => toggle().catch(showError)}>
            {state.phase === "recording" ? "Send" : busy ? "Interrupt and talk" : "Talk"}
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <Conversation turns={state.history} />
        </PanelSectionRow>
        {busy && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => cancel().catch(showError)}>Stop</ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>

      <PanelSection title="Send my words to">
        <PanelSectionRow>
          <DropdownItem
            rgOptions={[
              { data: "claude", label: "Claude Code" },
              { data: "codex", label: "Codex" },
              { data: "opencode", label: "OpenCode" },
              { data: "dictation", label: "Text field (dictation)" },
              { data: "orca", label: "Orca terminal" },
            ]}
            selectedOption={config.target}
            onChange={(o) => {
              save({ target: o.data }).then(runCheck, showError);
            }}
          />
        </PanelSectionRow>
        {agent && (
          <>
            <PanelSectionRow>
              <ButtonItem layout="below" label="Folder" description={config.cwd} onClick={pickFolder}>
                Choose folder
              </ButtonItem>
            </PanelSectionRow>
            <PanelSectionRow>
              <DropdownItem
                label={`${AGENTS[agent]} can`}
                rgOptions={[
                  { data: "read", label: "Read files and search" },
                  ...(agent === "claude" ? [{ data: "ask", label: "Ask me for anything else" }] : []),
                  { data: "edit", label: "Also edit files" },
                  { data: "full", label: "Do anything" },
                ]}
                selectedOption={config[`${agent}_permission`]}
                onChange={(o) => setPermission(agent, o.data)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <OptionPicker
                key={agent}
                label="Model"
                source={agent}
                value={config[`${agent}_model`]}
                allowDefault
                onChange={(model) => set({ [`${agent}_model`]: model })}
                onType={() => edit("Model", `${agent}_model`)}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={!state.has_session && !state.history.length}
                onClick={() => newSession().catch(showError)}
              >
                Start a new conversation
              </ButtonItem>
            </PanelSectionRow>
          </>
        )}
        {config.target === "orca" && (
          <>
            {row("Orca command", "orca_cli", "Full path to the Orca app's command")}
            {row("Terminal", "orca_terminal", "Shown by: orca terminal list")}
          </>
        )}
      </PanelSection>

      <PanelSection title="Speech">
        <PanelSectionRow>
          <DropdownItem
            label="Speak using"
            rgOptions={PROVIDERS}
            selectedOption={config.tts_provider}
            onChange={(o) => set({ tts_provider: o.data })}
          />
        </PanelSectionRow>
        {config.tts_provider === "local" ? (
          <PanelSectionRow>
            <OptionPicker
              key="local"
              label="Voice"
              source="voices"
              value={config.tts_local_voice}
              onChange={(voice) => setVoice({ tts_local_voice: voice })}
            />
          </PanelSectionRow>
        ) : (
          <>
            {config.tts_provider === "lan"
              ? row("Speaking address", "tts_lan_url", "For example http://192.168.1.20:8880/v1")
              : row("Speaking address", "tts_cloud_url")}
            <PanelSectionRow>
              <OptionPicker
                key={`${config.tts_provider}${config.tts_lan_url}${config.tts_cloud_url}${config.has_api_key}`}
                label="Speaking model"
                source="tts"
                value={config.tts_remote_model}
                onChange={(value) => set({ tts_remote_model: value })}
                onType={() => edit("Speaking model", "tts_remote_model")}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <OptionPicker
                key={`${config.tts_provider}${config.tts_lan_url}${config.tts_cloud_url}${config.has_api_key}`}
                label="Voice"
                source="voices"
                value={config.tts_remote_voice}
                onChange={(voice) => setVoice({ tts_remote_voice: voice })}
                onType={() => edit("Voice", "tts_remote_voice")}
              />
            </PanelSectionRow>
          </>
        )}
        <PanelSectionRow>
          <ToggleField label="Read replies aloud" checked={config.speak} onChange={(speak) => set({ speak })} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField label="Start and stop sounds" checked={config.cues} onChange={(cues) => set({ cues })} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ToggleField
            label="Show progress over games"
            description="Stays in the corner until the reply ends"
            checked={config.indicator}
            onChange={(indicator) => set({ indicator })}
          />
        </PanelSectionRow>
        <PanelSectionRow>
          <DropdownItem
            label="Understand me using"
            rgOptions={PROVIDERS}
            selectedOption={config.stt_provider}
            onChange={(o) => set({ stt_provider: o.data })}
          />
        </PanelSectionRow>
        {config.stt_provider === "local" ? (
          <PanelSectionRow>
            <DropdownItem
              label="Accuracy"
              rgOptions={[
                { data: "base.en", label: "Faster" },
                { data: "small.en", label: "More accurate" },
              ]}
              selectedOption={config.stt_local_model}
              onChange={(o) => set({ stt_local_model: o.data })}
            />
          </PanelSectionRow>
        ) : (
          <>
            {config.stt_provider === "lan"
              ? row("Listening address", "stt_lan_url", "For example http://192.168.1.20:2022/v1")
              : row("Listening address", "stt_cloud_url")}
            <PanelSectionRow>
              <OptionPicker
                key={`${config.stt_provider}${config.stt_lan_url}${config.stt_cloud_url}${config.has_api_key}`}
                label="Listening model"
                source="stt"
                value={config.stt_remote_model}
                onChange={(value) => set({ stt_remote_model: value })}
                onType={() => edit("Listening model", "stt_remote_model")}
              />
            </PanelSectionRow>
          </>
        )}
        {cloud && (
          <PanelSectionRow>
            <ButtonItem
              layout="below"
              label="API key"
              description={config.has_api_key ? "Saved" : "Not set"}
              onClick={() => edit("API key", "cloud_api_key", "Sent only to the cloud addresses above", true)}
            >
              Change
            </ButtonItem>
          </PanelSectionRow>
        )}
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={busy} onClick={() => testVoice().catch(showError)}>
            Test the voice
          </ButtonItem>
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Buttons">
        <PanelSectionRow>
          <ToggleField
            label="Button shortcut"
            checked={config.combo_enabled}
            onChange={(combo_enabled) => set({ combo_enabled })}
          />
        </PanelSectionRow>
        {config.combo_enabled && (
          <>
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                label="Shortcut"
                description={learning ? "Press the buttons together, then let go" : config.combo.join(" + ")}
                disabled={learning}
                onClick={() => {
                  setLearning(true);
                  // Let go of A first, so it is not recorded as part of the shortcut.
                  setTimeout(() => learnCombo().catch((e) => { setLearning(false); showError(e); }), 600);
                }}
              >
                {learning ? "Waiting" : "Change shortcut"}
              </ButtonItem>
            </PanelSectionRow>
            <PanelSectionRow>
              <DropdownItem
                label="How it works"
                rgOptions={[
                  { data: "hold", label: "Hold to talk" },
                  { data: "toggle", label: "Press to start and stop" },
                ]}
                selectedOption={config.trigger_mode}
                onChange={(o) => set({ trigger_mode: o.data })}
              />
            </PanelSectionRow>
            <PanelSectionRow>
              <DropdownItem
                label="Controller"
                rgOptions={[
                  { data: "deck", label: "Built-in controls" },
                  { data: "steam", label: "Any, through Steam" },
                ]}
                selectedOption={config.combo_source}
                onChange={(o) => set({ combo_source: o.data })}
              />
            </PanelSectionRow>
          </>
        )}
        <PanelSectionRow>
          <SliderField
            label="Stop after a pause of"
            description="When you press Talk instead of holding buttons"
            value={config.silence_seconds}
            min={0.5}
            max={5}
            step={0.5}
            showValue
            valueSuffix=" s"
            onChange={(silence_seconds) => set({ silence_seconds })}
          />
        </PanelSectionRow>
      </PanelSection>

      <PanelSection title="Setup">
        <Status problems={problems} />
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => showModal(<SetupModal onDone={runCheck} />)}>
            Set up speech and agents
          </ButtonItem>
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={runCheck}>Check again</ButtonItem>
        </PanelSectionRow>
      </PanelSection>
    </>
  );
}

export default definePlugin(() => {
  let lastError = "";
  let waiting: Approval | null = null;
  let shown: { id: number; close: () => void } | null = null;
  const onState = addEventListener<[State]>("voicemode_state", (s) => {
    // Notifications are the only feedback visible over a running game.
    updateIndicator(s, showProgress, () => waiting && openApproval(waiting));
    waiting = s.approval;
    if (shown && s.approval?.id !== shown.id) {
      shown.close();
      shown = null;
    }
    if (s.approval && !shown) {
      shown = { id: s.approval.id, close: openApproval(s.approval).Close };
    }
    if (s.error && s.error !== lastError) showError(s.error);
    lastError = s.error;
  });
  const onDictate = addEventListener<[string]>("voicemode_dictate", (text) => {
    (window as any).SteamClient.Input.ControllerKeyboardSendText(text);
  });
  getState().then(
    ({ config }) => {
      showProgress = config.indicator;
      setSteamInput(config.combo_enabled && config.combo_source === "steam");
    },
    (e) => console.error("[VoiceMode] could not load settings", e),
  );

  return {
    name: "VoiceMode",
    titleView: <div className={staticClasses.Title}>VoiceMode</div>,
    content: <Content />,
    icon: <FaMicrophone />,
    onDismount() {
      shown?.close();
      hideIndicator();
      removeEventListener("voicemode_state", onState);
      removeEventListener("voicemode_dictate", onDictate);
      setSteamInput(false);
    },
  };
});
