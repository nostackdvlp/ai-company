# Motion Specification — Система движения и микроанимаций

Техническая спецификация анимационной системы платформы. Определяет токены движения, паттерны переходов, микро-взаимодействия и правила доступности (prefers-reduced-motion).

---

## 1. Шкала длительностей (Duration Tokens)

| Токен | Значение | Назначение |
|-------|----------|------------|
| `--duration-instant` | `0ms` | Мгновенные изменения (переключение тем, смена атрибутов без визуального перехода) |
| `--duration-fast` | `120ms` | Hover/focus состояния кнопок, ссылок, иконок; тосты (появление) |
| `--duration-normal` | `200ms` | Стандартные переходы: раскрытие панелей, табы, дропдауны, модалки (появление оверлея) |
| `--duration-slow` | `320ms` | Сложные переходы: навигация между страницами, анимация контента модалок, скелетоны → контент |
| `--duration-slow-plus` | `480ms` | Входные/выходные анимации полноэкранных модалок, сложные цепочки (stagger) |

**CSS-переменные:**
```css
:root {
  --duration-instant: 0ms;
  --duration-fast: 120ms;
  --duration-normal: 200ms;
  --duration-slow: 320ms;
  --duration-slow-plus: 480ms;
}
```

---

## 2. Эйзинг-функции (Easing Tokens)

| Токен | cubic-bezier / spring | Описание | Использование |
|-------|----------------------|----------|---------------|
| `--ease-standard` | `cubic-bezier(0.4, 0, 0.2, 1)` | Material «standard» — плавный старт и финиш | Большинство переходов: цвет, фон, тень, трансформации |
| `--ease-expressive` | `cubic-bezier(0.34, 1.56, 0.64, 1)` | «Пружинный» overshoot — живой, дружелюбный отклик | Кнопки (press→release), чекбоксы, переключатели, бейджи успеха |
| `--ease-entrance` | `cubic-bezier(0, 0, 0.2, 1)` | Быстрый выход, медленный вход — элементы «выезжают» | Появление модалок, тултипов, тостов, дропдаунов |
| `--ease-exit` | `cubic-bezier(0.4, 0, 1, 1)` | Медленный старт, быстрый уход — элементы «уезжают» | Исчезновение модалок, тултипов, тостов |
| `--ease-spring` | `spring(1, 0.85, 0.15)`* | Физическая пружина (damping=0.85, stiffness=150) | Drag-and-drop, интерактивные ползунки, пульсация загрузки |

> *`spring()` — концептуальная запись; в CSS реализуется через `cubic-bezier(0.34, 1.56, 0.64, 1)` для простых случаев или JS (WAAPI) для сложных.

**CSS-переменные:**
```css
:root {
  --ease-standard: cubic-bezier(0.4, 0, 0.2, 1);
  --ease-expressive: cubic-bezier(0.34, 1.56, 0.64, 1);
  --ease-entrance: cubic-bezier(0, 0, 0.2, 1);
  --ease-exit: cubic-bezier(0.4, 0, 1, 1);
  --ease-spring: cubic-bezier(0.34, 1.56, 0.64, 1); /* fallback */
}
```

---

## 3. Паттерны переходов (Transition Patterns)

### 3.1 Навигация между разделами (Tab/Page Switch)
| Этап | Длительность | Эйзинг | Свойства |
|------|--------------|--------|----------|
| Fade-out старого контента | `--duration-fast` | `--ease-exit` | `opacity`, `transform: translateY(4px)` |
| Fade-in нового контента | `--duration-normal` | `--ease-entrance` | `opacity`, `transform: translateY(0)` |
| Индикатор активной вкладки | `--duration-normal` | `--ease-expressive` | `transform: translateX()`, `width` |

**Правило:** анимации старого и нового контента идут параллельно (не последовательно).

### 3.2 Модальные окна (Modal)
| Этап | Длительность | Эйзинг | Свойства |
|------|--------------|--------|----------|
| Оверлей (backdrop) | `--duration-fast` | `--ease-standard` | `opacity` (0 → 1 / 1 → 0) |
| Контейнер модалки (вход) | `--duration-slow` | `--ease-entrance` | `opacity`, `transform: scale(0.96) translateY(8px)` → `scale(1) translateY(0)` |
| Контейнер модалки (выход) | `--duration-fast` | `--ease-exit` | `opacity`, `transform: scale(0.98) translateY(4px)` |
| Фокус | instant | — | `focus` на первый интерактивный элемент после завершения входа |

### 3.3 Тултипы (Tooltip) и Поповеры (Popover)
| Этап | Длительность | Эйзинг | Свойства |
|------|--------------|--------|----------|
| Появление | `--duration-fast` | `--ease-entrance` | `opacity`, `transform: translateY(4px) scale(0.98)` → `translateY(0) scale(1)` |
| Исчезновение | `--duration-fast` | `--ease-exit` | `opacity`, `transform` |

on-fast` | `--ease-entrance` | `opacity`, `transform: translateY(2px)` |
| Исчезновение | `--duration-fast` | `--ease-exit` | `opacity`, `transform: translateY(2px)` |

---

## 4. Микро-взаимодействия (Micro-interactions)

### 4.1 Кнопки (Buttons)
- **Hover:** `transform: translateY(-1px); box-shadow: 0 4px 12px rgba(0,0,0,0.1);` (Длительность: `--duration-fast`, эйзинг: `--ease-standard`)
- **Active / Press:** `transform: scale(0.97) translateY(0); box-shadow: 0 1px 3px rgba(0,0,0,0.15);` (Длительность: `100ms`, эйзинг: `--ease-exit`)
- **Focus Ring:** `outline: 2px solid var(--accent); outline-offset: 2px;` (Длительность: `--duration-fast`)

### 4.2 Поля ввода (Inputs & Textareas)
- **Focus:** `border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft);` (Длительность: `--duration-fast`, эйзинг: `--ease-standard`)
- **Error state shake:** При ошибке валидации применяется микроанимация `shake` (0ms -> 100ms -> 200ms -> 300ms, смещение по X: `0 -> -4px -> 4px -> -2px -> 2px -> 0`, эйзинг: `--ease-standard`).

### 4.3 Чекбоксы и переключатели (Checkboxes & Toggles)
- **Check / Toggle ON:** `transform: scale(1.1) -> scale(1);` с пружинным эйзингом `--ease-expressive` (Длительность: `--duration-fast`). Изменение фонового цвета через `--ease-standard`.

### 4.4 Вкладки (Tabs)
- **Переключение:** Индикатор подчеркивания скользит с изменением `width` и `transform: translateX()` (Длительность: `--duration-normal`, эйзинг: `--ease-standard`).

### 4.5 Дропдауны (Dropdowns)
- **Раскрытие:** `opacity: 0; transform: translateY(-6px) scale(0.98);` → `opacity: 1; transform: translateY(0) scale(1);` (Длительность: `--duration-normal`, эйзинг: `--ease-entrance`).

### 4.6 Тосты (Toasts & Notifications)
- **Появление:** `opacity: 0; transform: translateX(20px);` → `opacity: 1; transform: translateX(0);` (Длительность: `--duration-fast`, эйзинг: `--ease-entrance`).
- **Автоскрытие:** Плавное уменьшение `opacity` до 0 и `max-height` до 0 (Длительность: `--duration-normal`, эйзинг: `--ease-exit`).

---

## 5. Состояния загрузки (Loading States)

### 5.1 Спиннеры (Spinners)
- **Вращение:** `transform: rotate(360deg)` бесконечно (Длительность: `800ms`, эйзинг: `linear`).
- **Пульсация:** `opacity: 0.4` ↔ `opacity: 1` (Длительность: `1000ms`, эйзинг: `ease-in-out`, бесконечно).

### 5.2 Скелетоны (Skeleton Screens)
- **Шиммер-градиент:** Перемещение белого блика слева направо по фону скелетона.
  - `background: linear-gradient(90deg, var(--panel2) 25%, var(--line) 50%, var(--panel2) 75%); background-size: 200% 100%;`
  - Анимация: `background-position: 200% 0` → `background-position: -200% 0` (Длительность: `1400ms`, эйзинг: `linear`, бесконечно).

---

## 6. Доступность: Уважение к предпочтениям движения (prefers-reduced-motion)

Для пользователей, у которых в системе включена настройка «Уменьшение движения» (`prefers-reduced-motion: reduce`), анимационная система применяет следующие правила:

1. **Отключение масштабных трансформаций и смещений:** `scale()`, `translateX/Y()`, `rotate()` заменяются на мгновенные (`--duration-instant`) переходы или чистый `opacity` (fade).
2. **Длительности:** Все длительности переходов принудительно устанавливаются в `0ms` (или `1ms` для сохранения срабатывания JS-триггеров событий `transitionend`).
3. **Спиннеры и шиммеры:** Анимация вращения спиннеров заменяется на статичный индикатор или текстовый статус («Загрузка...»), шиммер-скелетоны прекращают движение и отображаются как спокойный однотонный пульсирующий блок.

**Реализация в CSS:**
```css
@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
    scroll-behavior: auto !important;
  }
}
```
