const BASE = `${import.meta.env.BASE_URL}api`;

function initData() {
  return window.Telegram?.WebApp?.initData || "";
}

async function request(path, options = {}) {
  const response = await fetch(`${BASE}${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", "X-Init-Data": initData(), ...(options.headers || {}) },
  });
  if (!response.ok) {
    const error = new Error(`HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

export const api = {
  me: () => request("/me"),
  save: (chatId, changes) => request(`/chats/${chatId}/settings`, { method: "PATCH", body: JSON.stringify(changes) }),
};

export const insideTelegram = () => Boolean(initData());
