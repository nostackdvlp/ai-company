# Спецификация интерактивных компонентов

> Основано на токенах из `Concept.md` (часть 1) и `DesignSystem.md` (часть 2).
> Все цвета, радиусы, тени, типографика и тайминги берутся из дизайн-системы — новые визуальные токены не вводятся.

---

## 1. Button

### Анатомия (слои)
| Слой | Селектор | Назначение |
|------|----------|------------|
| Контейнер | `.btn` | Корневой элемент (`<button>`), фокус-контур, тени, радиус `--radius-md` (8px) |
| Контент | `.btn__content` | Flex-контейнер: иконка (prefix/suffix) + текст |
| Спиннер | `.btn__spinner` | Заменяет контент в состоянии `loading` |

### Варианты (variant)
| Вариант | Фон | Бордер | Текст | Токены |
|---------|-----|--------|-------|--------|
| `primary` | `var(--accent)` | `var(--accent)` | `#fff` | `--accent`, `--accent-soft` |
| `secondary` | `var(--panel)` | `var(--line)` | `var(--text)` | `--panel`, `--line`, `--panel2` (hover) |
| `ghost` | `transparent` | `transparent` | `var(--accent)` | `--accent`, `--accent-soft` (hover bg) |
| `danger` | `var(--bad-soft)` | `var(--bad)` | `var(--bad)` | `--bad`, `--bad-soft` |
| `success` | `var(--ok-soft)` | `var(--ok)` | `var(--ok)` | `--ok`, `--ok-soft` |

### Размеры (size)
| Размер | Padding (y x) | Font-size | Gap | Radius |
|--------|---------------|-----------|-----|--------|
| `sm` | `4px 8px` | `12px` | `6px` | `--radius-sm` (6px) |
| `md` | `6px 12px` | `14px` | `8px` | `--radius-md` (8px) |
| `lg` | `10px 16px` | `15px` | `10px` | `--radius-lg` (12px) |

### Матрица состояний
| Состояние | Контейнер | Контент | Спиннер | ARIA |
|-----------|-----------|---------|---------|------|
| `default` | base | visible | hidden | — |
| `hover` | `bg: var(--panel2)` / `var(--accent-soft)` | — | — | — |
| `focus-visible` | `outline: 2px solid var(--accent); outline-offset: 2px` | — | — | — |
| `active` | `transform: scale(0.97)` | — | — | — |
| `disabled` | `opacity: 0.5; cursor: not-allowed` | `opacity: 0.7` | hidden | `aria-disabled="true"` |
| `loading` | `cursor: wait` | hidden | visible (spin 800ms linear) | `aria-busy="true"` |

### Responsive
- На `< 480px`: `size="md"` → `size="sm"` для кнопок в группах.
- `icon-only` на мобильных: `padding: 6px` (квадратная hit-area ≥ 44×44px).

### ARIA / Доступность
- `type="button"` (явно).
- `aria-pressed` для toggle-кнопок.
- `aria-label` обязателен для `icon-only`.
- Фокус-ловушка не требуется (нативный `<button>`).

### Props API (TypeScript)
```ts
interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger' | 'success';
  size?: 'sm' | 'md' | 'lg';
  loading?: boolean;
  iconOnly?: boolean;
  startIcon?: React.ReactNode;
  endIcon?: React.ReactNode;
  fullWidth?: boolean;
}
```

### ButtonGroup
```ts
interface ButtonGroupProps {
  children: React.ReactElement<ButtonProps>[];
  ariaLabel?: string;
  justified?: boolean;
}
```

---

## 2. Input / Textarea

### Анатомия
| Слой | Селектор | Назначение |
|------|----------|------------|
| Обёртка | `.field` | `display: flex; flex-direction: column; gap: 4px;` |
| Лейбл | `.field__label` | `font-size: 14px; font-weight: 500; color: var(--text);` |
| Контейнер инпута | `.field__input-wrapper` | `position: relative; display: flex; align-items: center;` |
| Префикс | `.field__prefix` | Иконка/текст слева (`color: var(--muted)`) |
| Инпут | `.field__input` | Нативный `<input>` / `<textarea>` |
| Суффикс | `.field__suffix` | Иконка/кнопка справа |
| Хелпер / Ошибка | `.field__message` | `font-size: 12px; color: var(--muted) / var(--bad)` |

### Матрица состояний
| Состояние | Бордер | Фон | Фокус | Сообщение |
|-----------|--------|-----|-------|-----------|
| `default` | `var(--line)` | `var(--panel)` | — | helper (muted) |
| `hover` | `var(--muted)` | `var(--panel)` | — | — |
| `focus-visible` | `var(--accent)` | `var(--panel)` | `outline: 2px solid var(--accent); outline-offset: 2px; box-shadow: 0 0 0 3px var(--accent-soft)` | — |
| `disabled` | `var(--line)` | `var(--panel2)` | — | — |
| `error` | `var(--bad)` | `var(--panel)` | `box-shadow: 0 0 0 3px var(--bad-soft)` | error text (`var(--bad)`) |
| `loading` | `var(--line)` | `var(--panel)` | спиннер в суффиксе | `aria-busy="true"` |

### Responsive
- На `< 480px`: `width: 100%` (уже по умолчанию).
- `textarea`: `min-height: 100px`, `resize: vertical`.

### Маска ввода (mask)
- Реализуется через `inputmode` + JS-маска (например, `imaskjs`).
- Токены не затрагиваются.

### ARIA / Доступность
- `label` связан через `htmlFor` / `id`.
- `aria-describedby` → id хелпера/ошибки.
- `aria-invalid="true"` в состоянии ошибки.
- `aria-required` при обязательности.
- Фокус-ловушка не требуется (нативный инпут).

### Props API (TypeScript)
```ts
interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  helperText?: string;
  errorText?: string;
  startIcon?: React.ReactNode;
  endIcon?: React.ReactNode;
  mask?: string;
  fullWidth?: boolean;
}

interface TextareaProps extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  label?: string;
  helperText?: string;
  errorText?: string;
  minRows?: number;
  maxRows?: number;
  fullWidth?: boolean;
}
```## 4. Checkbox / Radio / Switch (продолжение)

### Switch специфика
| Свойство | Значение |
|----------|----------|
| `track-width` | `44px` |
| `track-height` | `24px` |
| `thumb-width` | `20px` |
| `thumb-height` | `20px` |
| thumb `border-radius` | `50%` |
| track `border-radius` | `12px` |
| thumb `background` | `#fff` |
| track `background` (unselected) | `var(--line)` |
| track `background` (selected) | `var(--accent)` |
| thumb `transform` (selected) | `translateX(20px)` |

### Props API (TypeScript)
```ts
interface CheckboxProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  error?: boolean;
}

interface SwitchProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
}
```

---

## 5. Tabs

### Анатомия
| Слой | Селектор | Назначение |
|------|----------|------------|
| Контейнер | `.tabs` | Flex или Grid обёртка |
| Список вкладок | `.tabs__list` | `role="tablist"`, граница снизу `var(--line)` |
| Вкладка | `.tabs__tab` | Кнопка вкладки (`role="tab"`, `aria-selected`) |
| Панель | `.tabs__panel` | Контент вкладки (`role="tabpanel"`, `aria-labelledby`) |

### Матрица состояний (вкладка)
| Состояние | Стили |
|-----------|-------|
| `default` | `color: var(--muted); border-bottom: 2px solid transparent` |
| `hover` | `color: var(--text)` |
| `active / selected` | `color: var(--accent); border-bottom: 2px solid var(--accent); font-weight: 600` |
| `focus-visible` | `outline: 2px solid var(--accent); outline-offset: -2px` |

### Props API (TypeScript)
```ts
interface TabItem {
  id: string;
  label: string;
  content: React.ReactNode;
  disabled?: boolean;
}

interface TabsProps {
  items: TabItem[];
  defaultActiveId?: string;
  onChange?: (id: string) => void;
}
```

---

## 6. Modal / Drawer

### Анатомия
| Слой | Селектор | Назначение |
|------|----------|------------|
| Бэкдроп | `.modal__backdrop` | `position: fixed; inset: 0; background: rgba(0,0,0,0.5); backdrop-filter: blur(4px);` |
| Окно | `.modal__container` | `background: var(--panel); border-radius: 12px; box-shadow: var(--shadow); max-width: 500px;` |
| Шапка | `.modal__header` | Заголовок + кнопка закрытия (`.btn.ghost`) |
| Тело | `.modal__body` | `overflow-y: auto; padding: 16px;` |
| Футер | `.modal__footer` | Кнопки действий (Primary + Secondary) |

### Фокус-ловушка (Focus Trap)
- При открытии фокус переносится на первый интерактивный элемент (или кнопку закрытия).
- Tab / Shift+Tab циклически перебирают элементы внутри `.modal__container`.
- Закрытие по клавише `Esc`.

### ARIA
- `role="dialog"`, `aria-modal="true"`, `aria-labelledby="modal-title"`.

### Props API (TypeScript)
```ts
interface ModalProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
  size?: 'sm' | 'md' | 'lg' | 'fullscreen';
}
```

---

## 7. Tooltip / Popover

### Анатомия
| Слой | Селектор | Назначение |
|------|----------|------------|
| Триггер | `.tooltip__trigger` | Оборачиваемый элемент |
| Всплывающее окно | `.tooltip__content` | `position: absolute; z-index: 1000; background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 6px 10px; font-size: 12px; box-shadow: var(--shadow);` |

### ARIA
- `aria-describedby` на триггере ссылается на id всплывающей подсказки (`role="tooltip"`).

### Props API (TypeScript)
```ts
interface TooltipProps {
  content: React.ReactNode;
  placement?: 'top' | 'bottom' | 'left' | 'right';
  children: React.ReactNode;
}
```

---

## 8. Toast / Notification

### Анатомия
| Слой | Селектор | Назначение |
|------|----------|------------|
| Контейнер | `.toast-container` | `position: fixed; bottom: 16px; right: 16px; z-index: 9999; display: flex; flex-direction: column; gap: 8px;` |
| Тост | `.toast` | `background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 12px 16px; box-shadow: var(--shadow); display: flex; align-items: center; gap: 12px;` |
| Варианты | `.toast.success`, `.toast.error`, `.toast.info` | Используют `--ok`, `--bad`, `--info` палитру |

### ARIA
- `role="status"` или `role="alert"` для ошибок.

### Props API (TypeScript)
```ts
type ToastType = 'success' | 'error' | 'info' | 'warning';

interface ToastItem {
  id: string;
  type: ToastType;
  message: string;
  duration?: number;
}
```

---

## 9. Card (с hover-lift)

### Анатомия и состояния
- Стилизация основана на дизайн-системе (`.card`).
- Состояние наведения (`hover`): `transform: translateY(-4px); box-shadow: 0 8px 16px rgba(0,0,0,0.1); transition: transform 200ms cubic-bezier(0.4, 0, 0.2, 1);`

### Props API (TypeScript)
```ts
interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  hoverable?: boolean;
  padding?: 'none' | 'sm' | 'md' | 'lg';
}
```

---

## 10. Navigation (Sidebar, Breadcrumbs, Pagination)

### Sidebar
- Ширина: `220px` (на `< 900px` скрывается или превращается в drawer).
- Ссылки навигации: `.nav-link` с состоянием `--accent-soft` для активного пункта.

### Breadcrumbs
- Разделитель `/` (`color: var(--muted)`), текущая страница без ссылки (`color: var(--text)`, `font-weight: 600`).

### Pagination
- Кнопки «Назад / Вперед» (`.btn.secondary`), страницы (активная кнопка с `.btn.primary`).
