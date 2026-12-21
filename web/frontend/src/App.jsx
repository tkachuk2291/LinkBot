import { useEffect, useRef, useState } from "react";
import { api, insideTelegram } from "./api.js";

const SECTIONS = [
  {
    title: "Что присылать",
    rows: [
      { key: "send_media", icon: "🎬", label: "Видео и фото", hint: "Сам ролик или картинку из поста" },
      { key: "summary", icon: "📝", label: "Выжимка к видео", hint: "Gemini/Claude пишет, что в ролике" },
      { key: "music", icon: "🎵", label: "Музыка в фото-постах", hint: "Фото с треком приходит видео со звуком", needs: "send_media" },
      { key: "articles", icon: "📰", label: "Выжимка статей", hint: "Для обычных ссылок, не видео" },
    ],
  },
  {
    title: "Источники",
    rows: [
      { key: "instagram", icon: "📸", label: "Instagram" },
      { key: "tiktok", icon: "🎵", label: "TikTok" },
      { key: "youtube", icon: "▶️", label: "YouTube" },
    ],
  },
];

const CHOICES = [
  { key: "language", title: "Язык выжимки", options: [["ru", "Русский"], ["uk", "Українська"], ["en", "English"]] },
  { key: "length", title: "Длина выжимки", options: [["short", "Коротко"], ["full", "Подробно"]] },
];

function haptic(kind = "light") {
  window.Telegram?.WebApp?.HapticFeedback?.impactOccurred(kind);
}

function Toggle({ on, disabled, onChange }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      disabled={disabled}
      className={`toggle ${on ? "on" : ""}`}
      onClick={() => onChange(!on)}
    >
      <span />
    </button>
  );
}

function Notice({ settings }) {
  if (!settings.send_media && !settings.summary) {
    return <p className="notice">Видео и выжимка выключены — ссылки на ролики бот будет пропускать.</p>;
  }
  if (!settings.instagram && !settings.tiktok && !settings.youtube) {
    return <p className="notice">Все источники выключены — бот ответит только на статьи.</p>;
  }
  return null;
}

export default function App() {
  const [me, setMe] = useState(null);
  const [chatId, setChatId] = useState(null);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const timer = useRef(0);

  useEffect(() => {
    if (!insideTelegram()) {
      setError("Открой настройки из бота @link_parcer_bot — кнопка «⚙️ Настройки».");
      return;
    }
    api.me()
      .then((data) => {
        setMe(data);
        setChatId(data.chats[0]?.id ?? null);
      })
      .catch((e) => setError(e.status === 401 ? "Сессия устарела — открой настройки из бота заново." : "Не получилось загрузить настройки."));
  }, []);

  function flash(text) {
    setToast(text);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setToast(""), 1600);
  }

  function patchLocal(id, changes) {
    setMe((prev) => ({
      ...prev,
      chats: prev.chats.map((c) => (c.id === id ? { ...c, settings: { ...c.settings, ...changes } } : c)),
    }));
  }

  async function change(key, value) {
    const id = chatId;
    const before = me.chats.find((c) => c.id === id).settings[key];
    haptic();
    patchLocal(id, { [key]: value });
    try {
      await api.save(id, { [key]: value });
      flash("Сохранено");
    } catch {
      patchLocal(id, { [key]: before });
      window.Telegram?.WebApp?.HapticFeedback?.notificationOccurred("error");
      flash("Не сохранилось, попробуй ещё раз");
    }
  }

  if (error) {
    return (
      <main className="app center">
        <div className="logo">🔗</div>
        <p className="muted">{error}</p>
      </main>
    );
  }

  if (!me) {
    return (
      <main className="app center">
        <div className="spinner" />
      </main>
    );
  }

  const chat = me.chats.find((c) => c.id === chatId);
  const s = chat.settings;

  return (
    <main className="app">
      <header className="head">
        <div className="logo">🔗</div>
        <div>
          <h1>LinkParcer</h1>
          <p className="muted">Что делать со ссылками</p>
        </div>
      </header>

      {me.chats.length > 1 && (
        <nav className="chats">
          {me.chats.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`chip ${c.id === chatId ? "active" : ""}`}
              onClick={() => {
                haptic();
                setChatId(c.id);
              }}
            >
              {c.kind === "private" ? "💬 " : "📢 "}
              {c.title}
            </button>
          ))}
        </nav>
      )}

      <Notice settings={s} />

      {SECTIONS.map((section) => (
        <section key={section.title}>
          <h2>{section.title}</h2>
          <div className="card">
            {section.rows.map((row) => {
              const disabled = row.needs && !s[row.needs];
              return (
                <label key={row.key} className={`row ${disabled ? "disabled" : ""}`}>
                  <span className="icon">{row.icon}</span>
                  <span className="text">
                    <span className="label">{row.label}</span>
                    {row.hint && <span className="hint">{row.hint}</span>}
                  </span>
                  <Toggle on={s[row.key]} disabled={disabled} onChange={(v) => change(row.key, v)} />
                </label>
              );
            })}
          </div>
        </section>
      ))}

      {CHOICES.map((choice) => (
        <section key={choice.key} className={!s.summary && !s.articles ? "dim" : ""}>
          <h2>{choice.title}</h2>
          <div className="segments">
            {choice.options.map(([value, label]) => (
              <button
                key={value}
                type="button"
                className={s[choice.key] === value ? "active" : ""}
                onClick={() => s[choice.key] !== value && change(choice.key, value)}
              >
                {label}
              </button>
            ))}
          </div>
        </section>
      ))}

      <p className="foot muted">
        {chat.kind === "channel" ? "Настройки действуют для всего канала." : "Настройки для ссылок, которые ты присылаешь боту."}
      </p>

      <div className={`toast ${toast ? "show" : ""}`}>{toast}</div>
    </main>
  );
}
