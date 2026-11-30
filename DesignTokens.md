# Design Tokens — Фундаментальные визуальные примитивы

> Единый источник правды для дизайн-системы. Токены платформонезависимы: готовы к использованию в CSS (custom properties), Tailwind (theme.extend), Figma Variables, Style Dictionary и др.

---

## 1. Цветовая система

### 1.1 Семантические токены (Light / Dark)

| Токен | Light | Dark | Назначение |
|-------|-------|------|------------|
| `--color-bg` | `#f5f6f8` | `#0f1115` | Основной фон страницы |
| `--color-bg-elevated` | `#ffffff` | `#171a21` | Фон карточек, модалок, панелей |
| `--color-bg-subtle` | `#f0f2f5` | `#1e222b` | Второстепенные поверхности, ховеры |
| `--color-text` | `#16181d` | `#e7e9ee` | Основной текст |
| `--color-text-muted` | `#6b7280` | `#9aa1ad` | Второстепенный текст, плейсхолдеры |
| `--color-text-inverse` | `#ffffff` | `#0f1115` | Текст на акцентном фоне |
| `--color-border` | `#e3e6eb` | `#2a2f3a` | Границы, разделители |
| `--color-border-strong` | `#d1d5db` | `#3f4554` | Акцентные границы (фокус, ошибки) |
| `--color-accent` | `#4f46e5` | `#8b8cf8` | Основной брендовый акцент |
| `--color-accent-soft` | `#eef0ff` | `#25264a` | Мягкий фон для активных элементов |
| `--color-success` | `#15803d` | `#4ade80` | Успех, подтверждение |
| `--color-success-soft` | `#e8f6ed` | `#14301f` | Мягкий фон успеха |
| `--color-warning` | `#b45309` | `#fbbf24` | Предупреждение, ожидание |
| `--color-warning-soft` | `#fdf3e2` | `#352a12` | Мягкий фон предупреждения |
| `--color-danger` | `#b91c1c` | `#f87171` | Ошибка, деструктивные действия |
| `--color-danger-soft` | `#fdecec` | `#3a1717` | Мягкий фон ошибки |
| `--color-info` | `#0369a1` | `#38bdf8` | Информация, процесс |
| `--color-info-soft` | `#e6f3fb` | `#102c3a` | Мягкий фон информации |

### 1.2 Вариации состояний (State Layers)

Каждый семантический цвет имеет набор слоёв для интерактивных состояний. Формула: `background = base + overlay(opacity)`.

| Состояние | Overlay (Light) | Overlay (Dark) | Применение |
|-----------|-----------------|----------------|------------|
| `hover` | `rgba(0,0,0,0.04)` | `rgba(255,255,255,0.06)` | Наведение на интерактивные элементы |
| `active` / `pressed` | `rgba(0,0,0,0.08)` | `rgba(255,255,255,0.10)` | Момент клика / нажатия |
| `focus` | `rgba(79,70,229,0.18)` | `rgba(139,140,248,0.22)` | Кольцо фокуса (accent) |
| `disabled` | `opacity: 0.38` | `opacity: 0.38` | Неактивные элементы |
| `selected` | `rgba(79,70,229,0.12)` | `rgba(139,140,248,0.16)` | Выбранные пункты, активные табы |

> **CSS-паттерн** (пример для кнопки):
> ```css
> .btn {
>   --bg-base: var(--color-bg-elevated);
>   --bg-hover: color-mix(in srgb, var(--bg-base) 96%, black 4%);
>   --bg-active: color-mix(in srgb, var(--bg-base) 92%, black 8%);
>   background: var(--bg-base);
>   transition: background 150ms ease-out;
> }
> .btn:hover { background: var(--bg-hover); }
> .btn:active { background: var(--bg-active); }
> .btn:focus-visible { outline: 2px solid var(--color-accent); outline-offset: 2px; }
> .btn:disabled { opacity: 0.38; cursor: not-allowed; }
> ```

### 1.3 Примитивные палитры (для расширения)

```json
{
  "indigo": {
    "50": "#eef0ff", "100": "#e0e2fe", "200": "#c7c9fd", "300": "#a5a8fb",
    "400": "#8184f9", "500": "#6366f1", "600": "#4f46e5", "700": "#4338ca",
    "800": "#3730a3", "900": "#312e81", "950": "#1e1b4b"
  },
  "emerald": {
    "50": "#ecfdf5", "100": "#d1fae5", "500": "#10b981", "600": "#059669",
    "700": "#047857", "800": "#065f46", "900": "#064e3b"
  },
  "amber": {
    "50": "#fffbeb", "100": "#fef3c7", "500": "#f59e0b", "600": "#d97706",
    "700": "#b45309", "800": "#92400e", "900": "#78350f"
  },
  "rose": {
    "50": "#fff1f2", "100": "#ffe4e6", "500": "#f43f5e", "600": "#e11d48",
    "700": "#"
