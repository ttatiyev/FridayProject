import React, { useEffect, useRef, useState } from "react";

type Message = {
  role: "user" | "bot";
  text: string;
  payload?: any;
};

type ChatSession = {
  id: string;
  title: string;
  createdAt: string; // ISO-строка даты
};

const SAMPLE_PROMPTS = [
  "Введи БИН заказчика, чтобы проверить его риски и аффилированность…",
  "Вставь ссылку на тендер — оценим аффилированность и сверхприбыль…",
  "Напиши фильтр: “строительство дорог в Атырау > 500 млн за 2024 год”…",
];

const QUICK_ACTIONS = [
  "Проверить заказчика по БИН",
  "Проанализировать конкретный тендер (ссылка)",
  "Найти все тендеры по медоборудованию за 2024 год",
];

const STORAGE_KEY_SESSIONS = "aiProcureSessions";
const STORAGE_KEY_PREFIX_MESSAGES = "aiProcureMessages_";

async function sendMessageToAPI(message: string) {
  const res = await fetch("http://127.0.0.1:8000/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
  });

  const text = await res.text();

  if (!res.ok) {
    throw new Error(`Ошибка API ${res.status}: ${text}`);
  }

  try {
    return JSON.parse(text);
  } catch {
    throw new Error("Не удалось разобрать ответ API");
  }
}

async function analyzeFileOnAPI(file: File) {
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch("http://127.0.0.1:8000/api/analyze-doc", {
    method: "POST",
    body: formData,
  });

  const text = await res.text();
  if (!res.ok) {
    throw new Error(`Ошибка анализа документа: ${text}`);
  }
  return JSON.parse(text);
}

function detectKind(text: string): "bin" | "tender" | "search" {
  const trimmed = text.trim();
  if (/^\d{12}$/.test(trimmed)) return "bin";
  if (trimmed.startsWith("http://") || trimmed.startsWith("https://"))
    return "tender";
  return "search";
}

const App: React.FC = () => {
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState<string | null>(null);

  const [placeholderIndex, setPlaceholderIndex] = useState(0);
  const [placeholderText, setPlaceholderText] = useState("");

  const chatBodyRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // --- модалка скоринга ---
  const [riskModalOpen, setRiskModalOpen] = useState(false);
  const [riskModalData, setRiskModalData] = useState<any | null>(null);

  // === ИНИЦИАЛИЗАЦИЯ СЕССИЙ И СООБЩЕНИЙ ===

  // Загружаем список сессий из localStorage при первом рендере
  useEffect(() => {
    const stored = localStorage.getItem(STORAGE_KEY_SESSIONS);
    if (stored) {
      try {
        const parsed = JSON.parse(stored) as ChatSession[];
        if (parsed.length > 0) {
          setSessions(parsed);
          setActiveSessionId(parsed[0].id);
          return;
        }
      } catch {
        // игнорируем, если что-то не так
      }
    }

    // Если сессий нет — создаём первую
    const initial: ChatSession = {
      id: `session-${Date.now()}`,
      title: "Текущий диалог",
      createdAt: new Date().toISOString(),
    };
    setSessions([initial]);
    setActiveSessionId(initial.id);
  }, []);

  // Когда меняется активная сессия — подгружаем её сообщения
  useEffect(() => {
    if (!activeSessionId) return;
    const key = STORAGE_KEY_PREFIX_MESSAGES + activeSessionId;
    const stored = localStorage.getItem(key);
    if (stored) {
      try {
        const parsed = JSON.parse(stored) as Message[];
        setMessages(parsed);
        return;
      } catch {
        // ignore
      }
    }
    setMessages([]);
  }, [activeSessionId]);

  // Сохраняем список сессий в localStorage
  useEffect(() => {
    if (sessions.length === 0) return;
    localStorage.setItem(STORAGE_KEY_SESSIONS, JSON.stringify(sessions));
  }, [sessions]);

  // Сохраняем сообщения текущей сессии
  useEffect(() => {
    if (!activeSessionId) return;
    const key = STORAGE_KEY_PREFIX_MESSAGES + activeSessionId;
    localStorage.setItem(key, JSON.stringify(messages));
  }, [messages, activeSessionId]);

  // автоскролл вниз
  useEffect(() => {
    if (chatBodyRef.current) {
      chatBodyRef.current.scrollTop = chatBodyRef.current.scrollHeight;
    }
  }, [messages, loading]);

  // анимированный placeholder
  useEffect(() => {
    const current = SAMPLE_PROMPTS[placeholderIndex];
    let i = 0;
    let cancelled = false;

    setPlaceholderText("");

    const type = () => {
      if (cancelled) return;
      if (i <= current.length) {
        setPlaceholderText(current.slice(0, i));
        i += 1;
        setTimeout(type, 60);
      } else {
        setTimeout(() => {
          if (!cancelled) {
            setPlaceholderIndex(
              (prev) => (prev + 1) % SAMPLE_PROMPTS.length
            );
          }
        }, 1500);
      }
    };

    type();
    return () => {
      cancelled = true;
    };
  }, [placeholderIndex]);

  const handleSend = async (customText?: string) => {
    if (!activeSessionId) return;

    const textToSend = (customText ?? input).trim();
    if (!textToSend || loading) return;

    const kind = detectKind(textToSend);
    if (kind === "bin") {
      setStatus("Анализируем заказчика по БИН и его тендерную историю…");
    } else if (kind === "tender") {
      setStatus("Считаем скоринг тендера и аффилированность по ТЗ…");
    } else {
      setStatus("Формируем выборку тендеров и агрегируем риски…");
    }

    // Обновляем название сессии по первому запросу
    setSessions((prev) =>
      prev.map((s) =>
        s.id === activeSessionId
          ? {
              ...s,
              title:
                s.title === "Новый диалог" || s.title === "Текущий диалог"
                  ? textToSend.slice(0, 40)
                  : s.title,
            }
          : s
      )
    );

    const userMsg: Message = { role: "user", text: textToSend };
    setMessages((prev) => [...prev, userMsg]);

    if (!customText) setInput("");
    setLoading(true);

    try {
      const res = await sendMessageToAPI(textToSend);
      const botMsg: Message = {
        role: "bot",
        text: res.summary,
        payload: res,
      };
      setMessages((prev) => [...prev, botMsg]);
    } catch (err: any) {
      const msg =
        typeof err?.message === "string"
          ? err.message
          : "Неизвестная ошибка при запросе к API";
      setMessages((prev) => [
        ...prev,
        { role: "bot", text: "Ошибка: " + msg },
      ]);
    } finally {
      setLoading(false);
      setStatus(null);
    }
  };

  const handleNewChat = () => {
    const newId = `session-${Date.now()}`;
    const newSession: ChatSession = {
      id: newId,
      title: "Новый диалог",
      createdAt: new Date().toISOString(),
    };
    setSessions((prev) => [newSession, ...prev]);
    setActiveSessionId(newId);
    setMessages([]);
  };

const handleDeleteSession = (sessionId: string) => {
  setSessions((prev) => {
    // Если это единственный чат — просто очищаем сообщения и сбрасываем заголовок
    if (prev.length === 1) {
      localStorage.removeItem(STORAGE_KEY_PREFIX_MESSAGES + sessionId);
      setMessages([]);
      return prev.map((s) =>
        s.id === sessionId ? { ...s, title: "Новый диалог" } : s
      );
    }

    // Удаляем историю сообщений для этой сессии
    localStorage.removeItem(STORAGE_KEY_PREFIX_MESSAGES + sessionId);

    const filtered = prev.filter((s) => s.id !== sessionId);

    // Если удаляем активный чат — переключаемся на первый оставшийся
    if (activeSessionId === sessionId) {
      const next = filtered[0];
      setActiveSessionId(next ? next.id : null);
      setMessages([]);
    }

    return filtered;
  });
};

  const handleQuickAction = (template: string) => {
    setInput(template);
  };

  const handleAttachClick = () => {
    fileInputRef.current?.click();
  };

  const handleFileChange = async (
    e: React.ChangeEvent<HTMLInputElement>
  ) => {
    if (!activeSessionId) return;

    const file = e.target.files?.[0];
    if (!file) return;

    // сообщение от пользователя
    setMessages((prev) => [
      ...prev,
      {
        role: "user",
        text: `📎 Прикреплён файл: ${file.name}`,
      },
    ]);

    setLoading(true);
    setStatus("Читаем документ и анализируем риски по ТЗ/договору…");

    try {
      const res = await analyzeFileOnAPI(file);
      const botMsg: Message = {
        role: "bot",
        text: res.summary,
        payload: res,
      };
      setMessages((prev) => [...prev, botMsg]);
    } catch (err: any) {
      const msg =
        typeof err?.message === "string"
          ? err.message
          : "Неизвестная ошибка анализа файла";
      setMessages((prev) => [
        ...prev,
        { role: "bot", text: "Ошибка анализа файла: " + msg },
      ]);
    } finally {
      setLoading(false);
      setStatus(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleVoiceClick = () => {
    alert("Голосовой ввод будет доступен в продовой версии. Сейчас используем текст 🙂");
  };

  // --- модалка скоринга ---

  const openRiskModal = (payload: any) => {
    if (!payload) return;
    setRiskModalData(payload);
    setRiskModalOpen(true);
  };

  const closeRiskModal = () => {
    setRiskModalOpen(false);
    setRiskModalData(null);
  };

  const getRiskData = () => {
    const risk =
      riskModalData?.raw_data?.risk ||
      riskModalData?.risk ||
      {};

    const labels: Record<string, string> = {
      x1_competition: "X1 — Конкуренция (уровень борьбы)",
      x2_non_consisted: "X2 — Несостоявшиеся закупки",
      x3_single_bid: "X3 — Закупки с одним участником",
      x4_repeat_winner: "X4 — Повторяющийся победитель",
      x5_bo_opaque: "X5 — Прозрачность бенефициаров",
      x6_price_anomaly: "X6 — Ценовые аномалии",
      x7_flagged: "X7 — Флаги контролирующих органов",
      x8_region: "X8 — Региональные риски",
      x9_amount: "X9 — Объём и дробление",
      x10_affiliation: "X10 — Аффилированность",
    };

    const keys = Object.keys(labels);

    const overall = risk.overall ?? "—";

    const items = keys.map((k) => {
      const raw = risk[k];
      const score = typeof raw === "number" ? raw : null; // 0–1
      return {
        key: k,
        label: labels[k],
        score,
      };
    });

    return { overall, items };
  };

  const renderRiskModal = () => {
    if (!riskModalOpen || !riskModalData) return null;

    const { overall, items } = getRiskData();

    const overallText =
      typeof overall === "number" ? `${overall}/100` : String(overall);

    return (
      <div className="modal-backdrop" onClick={closeRiskModal}>
        <div
          className="risk-modal"
          onClick={(e) => e.stopPropagation()}
        >
          <div className="risk-modal-header">
            <div>
              <div className="risk-modal-title">Детальный скоринг X1–X10</div>
              <div className="risk-modal-subtitle">
                Временная визуализация risk-модели для демо. Значения основаны на расчётах backend-модуля.
              </div>
            </div>
            <button className="risk-modal-close" onClick={closeRiskModal}>
              ✕
            </button>
          </div>

          <div className="risk-overall-card">
            <div className="risk-overall-label">Интегральный риск-скор</div>
            <div className="risk-overall-value">{overallText}</div>
            <div className="risk-overall-bar">
              <div
                className="risk-overall-bar-fill"
                style={{
                  width:
                    typeof overall === "number"
                      ? `${Math.min(overall, 100)}%`
                      : "0%",
                }}
              />
            </div>
          </div>

          <div className="risk-grid">
            {items.map((item) => (
              <div key={item.key} className="risk-row">
                <div className="risk-row-label">{item.label}</div>
                <div className="risk-row-bar-wrapper">
                  <div className="risk-row-bar">
                    <div
                      className="risk-row-bar-fill"
                      style={{
                        width:
                          item.score !== null
                            ? `${Math.min(item.score * 100, 100)}%`
                            : "0%",
                      }}
                    />
                  </div>
                  <div className="risk-row-score">
                    {item.score !== null
                      ? `${Math.round(item.score * 100)}/100`
                      : "—"}
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div className="risk-modal-footer">
            <div className="risk-legend">
              <span className="risk-legend-dot risk-legend-low" />
              <span>Низкий риск</span>
              <span className="risk-legend-dot risk-legend-mid" />
              <span>Средний риск</span>
              <span className="risk-legend-dot risk-legend-high" />
              <span>Высокий риск</span>
            </div>
            <div className="risk-footer-note">
              * В продовой версии сюда можно вывести формулу интегрального скоринга и расшифровку вкладов по X1–X10.
            </div>
          </div>
        </div>
      </div>
    );
  };

  return (
    <div className="app-root">
      <div className="bg-orbit bg-orbit-1" />
      <div className="bg-orbit bg-orbit-2" />

      {/* СЛЕВА — история чатов */}
      <aside className="sidebar">
        <div className="sidebar-header">
          <div className="logo-badge">AI</div>
          <div>
            <div className="sidebar-title-main">AI-Procure</div>
            <div className="sidebar-title-sub">ForteBank Hackathon</div>
          </div>
        </div>

        <button className="btn-primary" onClick={handleNewChat}>
          + Новый диалог
        </button>

        <div className="sidebar-section-title">История</div>
<div className="sidebar-sessions">
  {sessions.map((s) => (
    <div
      key={s.id}
      className={
        "session-item" +
        (s.id === activeSessionId ? " session-item-active" : "")
      }
      onClick={() => setActiveSessionId(s.id)}
    >
      <div className="session-main">
        <div className="session-title">{s.title}</div>
        <div className="session-date">
          {new Date(s.createdAt).toLocaleTimeString("ru-RU", {
            hour: "2-digit",
            minute: "2-digit",
          })}
        </div>
      </div>
      <button
        className="session-delete-btn"
        onClick={(e) => {
          e.stopPropagation(); // чтобы клик по ✕ не активировал чат
          handleDeleteSession(s.id);
        }}
        title="Удалить диалог"
      >
        ✕
      </button>
    </div>
  ))}
</div>

        <div className="sidebar-footer">
          <div className="badge-light">MVP Demo</div>
          <div className="sidebar-footer-text">
            Анализ БИН, тендеров и аффилированности в формате живого диалога.
          </div>
        </div>
      </aside>

      {/* ОСНОВНОЙ ЛЭЙАУТ */}
      <main className="chat-layout">
        <header className="chat-header">
          <div>
            <h1 className="chat-title">AI-Procure</h1>
            <p className="chat-subtitle">
              Введи БИН заказчика, ссылку на тендер или текстовый фильтр —
              AI-Procure оценит риски, аффилированность и выгодность закупки в
              режиме реального времени.
            </p>
          </div>
          <div className="chat-header-tags">
            <span className="pill pill-soft">Скоринг рисков</span>
            <span className="pill pill-soft">Аффилированность</span>
            <span className="pill pill-soft">Рынок &amp; прибыль</span>
          </div>
        </header>

        {status && (
          <div className="capabilities-bar" style={{ marginTop: 6 }}>
            <span className="capabilities-label">AI-Procure сейчас:</span>
            <span className="capabilities-pill">{status}</span>
          </div>
        )}

        <section className="quick-actions">
          {QUICK_ACTIONS.map((q) => (
            <button
              key={q}
              className="quick-chip"
              onClick={() => handleQuickAction(q)}
            >
              {q}
            </button>
          ))}
        </section>

        <section className="chat-body" ref={chatBodyRef}>
          {messages.length === 0 && !loading && (
            <div className="empty-state">
              <div className="empty-card">
                <div className="empty-title">Начни с любого запроса</div>
                <div className="empty-text">
                  Например:
                  <br />
                  «120240001234» — анализ БИН заказчика
                  <br />
                  «https://...tender...» — скоринг конкретного тендера
                </div>
              </div>
            </div>
          )}

          {messages.map((m, idx) => (
            <div
              key={idx}
              className={
                "chat-bubble " +
                (m.role === "user" ? "chat-bubble-user" : "chat-bubble-bot")
              }
            >
              <div className="chat-bubble-label">
                {m.role === "user" ? "Вы" : "AI-Procure"}
              </div>
              <div className="chat-bubble-text">{m.text}</div>

              {m.role === "bot" && m.payload && (
                <div className="bubble-actions">
                  <button
                    className="bubble-btn"
                    onClick={() =>
                      alert(
                        "Структурированные данные ответа:\n\n" +
                          JSON.stringify(m.payload, null, 2)
                      )
                    }
                  >
                    📄 Структура данных
                  </button>
                  {m.payload.raw_data?.risk && (
                    <button
                      className="bubble-btn"
                      onClick={() => openRiskModal(m.payload)}
                    >
                      🧩 Детали скоринга
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}

          {loading && (
            <div className="chat-bubble chat-bubble-bot">
              <div className="chat-bubble-label">AI-Procure</div>
              <div className="typing-indicator">
                <span className="typing-dot" />
                <span className="typing-dot" />
                <span className="typing-dot" />
              </div>
            </div>
          )}
        </section>

        <section className="capabilities-bar">
          <span className="capabilities-label">AI-Procure умеет:</span>
          <span className="capabilities-pill">
            Анализ БИН и истории заказчика
          </span>
          <span className="capabilities-pill">
            Скоринг конкретных тендеров
          </span>
          <span className="capabilities-pill">
            Поиск аномалий и сверхприбыли
          </span>
        </section>

        <section className="chat-input-bar">
          <button
            className="icon-btn"
            onClick={handleAttachClick}
            title="Прикрепить файл"
          >
            📎
          </button>

          <button
            className="icon-btn"
            onClick={handleVoiceClick}
            title="Голосовой ввод (демо)"
          >
            🎙️
          </button>

          <input
            ref={fileInputRef}
            type="file"
            style={{ display: "none" }}
            onChange={handleFileChange}
          />

          <input
            className="chat-input"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) =>
              e.key === "Enter" && !e.shiftKey && handleSend()
            }
            placeholder={
              placeholderText || "Введи БИН, ссылку на тендер или запрос…"
            }
          />

          <button
            className="send-btn"
            onClick={() => handleSend()}
            disabled={loading}
          >
            {loading ? "…" : "Отправить"}
          </button>
        </section>
      </main>

      {renderRiskModal()}
    </div>
  );
};

export default App;