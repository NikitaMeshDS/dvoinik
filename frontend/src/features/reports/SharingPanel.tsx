import { useEffect, useState, type FormEvent } from "react";
import { UserRound, UserPlus } from "lucide-react";
import { api, ignored, message } from "../../api";
import { Button, Notice } from "../../components";
import type { User } from "../../types";

export default function SharingPanel({ recordId }: { recordId: string }) {
  const [open, setOpen] = useState(false);
  const [shared, setShared] = useState<User[]>([]);
  const [username, setUsername] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (!open) return;
    let alive = true;
    api
      .request<{ shared_with: User[] }>(`/experiments/${recordId}/shares`)
      .then((result) => {
        if (alive) setShared(result.shared_with);
      })
      .catch((reason) => {
        if (alive && !ignored(reason)) setError(message(reason));
      });
    return () => {
      alive = false;
    };
  }, [recordId, open]);

  const grant = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api.request<{ shared_with: User[] }>(
        `/experiments/${recordId}/shares`,
        "POST",
        { username },
      );
      setShared(result.shared_with);
      setUsername("");
      setNotice("Доступ выдан только для чтения, сравнения и экспорта.");
    } catch (reason) {
      if (!ignored(reason)) setError(message(reason));
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (user: User) => {
    if (
      !window.confirm(`Закрыть доступ к этому исследованию для ${user.name}?`)
    )
      return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await api.request<{ shared_with: User[] }>(
        `/experiments/${recordId}/shares/${user.id}`,
        "DELETE",
      );
      setShared(result.shared_with);
      setNotice(
        "Доступ отозван. Ранее скачанные копии сервис удалить не может.",
      );
    } catch (reason) {
      if (!ignored(reason)) setError(message(reason));
    } finally {
      setBusy(false);
    }
  };

  return (
    <details
      className="disclosure sharing-panel"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        <UserPlus size={16} />
        Поделиться с командой
      </summary>
      <div className="disclosure-content">
        <p className="help">
          Укажите логин существующего аккаунта. Коллега увидит только этот
          снимок, без права запускать исследования, менять опрос или передавать
          доступ дальше. Администратор не получает доступ к чужим архивам
          автоматически.
        </p>
        {error && <Notice kind="error">{error}</Notice>}
        {notice && <Notice>{notice}</Notice>}
        <form className="sharing-form" onSubmit={grant}>
          <label className="field">
            <span>Логин коллеги</span>
            <input
              required
              maxLength={80}
              autoComplete="off"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
            />
          </label>
          <Button type="submit" disabled={busy}>
            {busy ? "Обновляем…" : "Выдать доступ для чтения"}
          </Button>
        </form>
        {shared.length > 0 && (
          <ul className="sharing-list" aria-label="Пользователи с доступом">
            {shared.map((user) => (
              <li key={user.id}>
                <UserRound size={18} aria-hidden="true" />
                <span>
                  <strong>{user.name}</strong>
                  <small>
                    {user.username} ·{" "}
                    {user.role === "manager" ? "Руководитель" : "Только чтение"}
                  </small>
                </span>
                <button
                  className="text-link"
                  disabled={busy}
                  onClick={() => void revoke(user)}
                >
                  Отозвать
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  );
}
