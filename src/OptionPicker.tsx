import { DropdownItem } from "@decky/ui";
import { useEffect, useState } from "react";
import { Agent, Option, listOptions } from "./backend";

const TYPE = "\u0000type";

/** A dropdown filled from what is actually available, with a way to type a name instead. */
export function OptionPicker(props: {
  label: string;
  source: Agent | "stt" | "tts" | "voices";
  value: string;
  allowDefault?: boolean;
  onChange: (value: string) => void;
  onType?: () => void;
}) {
  const [options, setOptions] = useState<Option[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let open = true;
    listOptions(props.source).then(
      (found) => open && setOptions(found),
      (e) => {
        if (!open) return;
        setOptions([]);
        setError(e instanceof Error ? e.message : String(e));
      },
    );
    return () => {
      open = false;
    };
  }, [props.source]);

  const choices = (options ?? []).map((o) => ({ data: o.id, label: o.label }));
  // Keep showing the current choice even if the list is still loading or no longer has it.
  if (props.value && !choices.some((c) => c.data === props.value)) {
    choices.unshift({ data: props.value, label: props.value });
  }
  if (props.allowDefault) choices.unshift({ data: "", label: "Default" });
  if (props.onType) choices.push({ data: TYPE, label: "Type a name…" });

  return (
    <DropdownItem
      label={props.label}
      description={error || (options ? undefined : "Loading the list")}
      rgOptions={choices}
      selectedOption={props.value}
      onChange={(o) => (o.data === TYPE ? props.onType?.() : props.onChange(o.data))}
    />
  );
}
