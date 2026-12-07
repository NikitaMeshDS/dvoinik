import { useEffect, useState, type FormEvent } from "react";
import { api, ignored, message } from "../../api";
import { Button, Notice } from "../../components";
import type { AudiencePreset } from "../../types";

export default function AudiencePresets({
  weights,
  onApply,
}: {
  weights: Record<string, number>;
  onApply: (weights: Record<string, number>) => void;
}) {
  const [items, setItems] = useState<AudiencePreset[]>([]);
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");

  useEffect(() => {
    let alive = true;
    api
      .request<{ audiences: AudiencePreset[] }>("/audiences")
      .then((result) => {
        if (alive) setItems(result.audiences);
      })
      .catch((reason) => {
        if (alive && !ignored(reason)) setError(message(reason));
      });
    return () => {
      alive = false;
    };
  }, []);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    setSaved("");
    try {
      const population = Object.fromEntries(
        Object.entries(weights).filter(([, weight]) => weight > 0),
      );
      const created = await api.request<AudiencePreset>("/audiences", "POST", {
        name,
        population,
        calibration_note: note,
      });
      setItems((current) => [...current, created]);
      setSelected(created.id);
      setSaved(
        `Сохранена версия ${created.version}. Состав прежних версий не изменён.`,
      );
    } catch (reason) {
      if (!ignored(reason)) setError(message(reason));
    } finally {
      setBusy(false);
    }
  };

  const apply = () => {
    const preset = items.find((item) => item.id === selected);
    if (preset)
      onApply(
        Object.fromEntries(
          Object.entries(preset.population).map(([segment, share]) => [
            segment,
            share * 100,
          ]),
        ),
      );
  };

  return (
    <div className="audience-presets">
      {error && <Notice kind="error">{error}</Notice>}
      {saved && <Notice>{saved}</Notice>}
      {items.length > 0 && (
        <div className="inline-actions">
          <label className="field">
            <span>Сохранённая версия</span>
            <select
              aria-label="Сохранённая аудитория"
              value={selected}
              onChange={(event) => setSelected(event.target.value)}
            >
              <option value="">Выберите аудиторию</option>
              {items.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} · версия {item.version}
                </option>
              ))}
            </select>
          </label>
          <Button disabled={!selected} onClick={apply}>
            Применить состав
          </Button>
        </div>
      )}
      {items.find((item) => item.id === selected)?.calibration_note && (
        <p className="help">
          Примечание исследователя:{" "}
          {items.find((item) => item.id === selected)?.calibration_note}
        </p>
      )}
      <form onSubmit={save} className="audience-preset-save">
        <label className="field">
          <span>Название текущего состава</span>
          <input
            required
            maxLength={80}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <label className="field">
          <span>Основание для состава и допущения</span>
          <textarea
            maxLength={1000}
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="Например: согласовано исследователем для пилота; банковская калибровка не проведена"
          />
        </label>
        <Button
          type="submit"
          disabled={
            busy || !Object.values(weights).some((weight) => weight > 0)
          }
        >
          {busy ? "Сохраняем…" : "Сохранить новую версию"}
        </Button>
      </form>
      <p className="help">
        Сохраняется только смесь известных сегментов. Примечание фиксирует
        основание исследователя, но не подтверждает калибровку на данных банка.
        Повторное сохранение с тем же именем создаёт новую версию.
      </p>
    </div>
  );
}
