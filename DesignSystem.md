# Дизайн-система платформы

Техническая спецификация визуального стиля, палитры цветов, типографики, сетки и базовых UI-компонентов интерфейса.

## 1. Концепция визуального стиля
Интерфейс платформы спроектирован с акцентом на интерактивную отзывчивость, дружелюбность и снижение когнитивной нагрузки. Используются мягкие закругления (border-radius: 8px — 16px), выраженные состояния наведения и фокуса, а также адаптивная цветовая палитра для светлой и тёмной тем.

## 2. Палитра цветов (CSS-переменные)

### Светлая тема (:root)
```css
:root {
  --bg: #f5f6f8;             /* Основной фон страницы */
  --panel: #fff;           /* Фон карточек и панелей */
  --panel2: #f0f2f5;       /* Второстепенный фон, ховеры */
  --text: #16181d;         /* Основной цвет текста */
  --muted: #6b7280;        /* Второстепенный текст, подсказки */
  --line: #e3e6eb;         /* Границы и разделители */
  --accent: #4f46e5;       /* Основной акцент (индиго) */
  --accent-soft: #eef0ff;  /* Мягкий акцент для фонов активных элементов */
  --ok: #15803d;           /* Успех / Готово */
  --ok-soft: #e8f6ed;      /* Мягкий фон успеха */
  --warn: #b45309;         /* Предупреждение / Пауза */
  --warn-soft: #fdf3e2;    /* Мягкий фон предупреждения */
  --bad: #b91c1c;          /* Ошибка / Отмена */
  --bad-soft: #fdecec;     /* Мягкий фон ошибки */
  --info: #0369a1;         /* Информация / Процесс */
  --info-soft: #e6f3fb;    /* Мягкий фон информации */
  --shadow: 0 1px 2px rgba(0,0,0,.05); /* Лёгкая тень компонентов */
}
```

### Тёмная тема (@media prefers-color-scheme: dark)
```css
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0f1115;
    --panel: #171a21;
    --panel2: #1e222b;
    --text: #e7e9ee;
    --muted: #9aa1ad;
    --line: #2a2f3a;
    --accent: #8b8cf8;
    --accent-soft: #25264a;
    --ok: #4ade80;
    --ok-soft: #14301f;
    --warn: #fbbf24;
    --warn-soft: #352a12;
    --bad: #f87171;
    --bad-soft: #3a1717;
    --info: #38bdf8;
    --info-soft: #102c3a;
    --shadow: none;
  }
}
```

## 3. Типографика
- Семейство шрифтов: `-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif`
- Базовый размер текста: `14px / 1.5`
- Заголовки:
  - `h1`: `20px`, жирность `700`
  - `h2`: `15px`, жирность `600`
  - `h3`: `14px`, жирность `600`
  - Вспомогательный текст (`.small`): `12px`

## 4. Сетка и контейнеры
- Главная структура: CSS Grid с боковой панелью шириной `220px` и гибкой основной областью `1fr` (`display: grid; grid-template-columns: 220px 1fr`).
- Адаптивность: при ширине экрана менее `900px` сетка переключается в одноколоночную (`grid-template-columns: 1fr`).

## 5. Компоненты UI

### Кнопки (.btn)
- Базовый стиль: `cursor: pointer; border: 1px solid var(--line); background: var(--panel); border-radius: 8px; padding: 6px 12px;`
- Состояние наведения (`:hover`): `background: var(--panel2)`
- Первичная кнопка (`.btn.primary`): `background: var(--accent); border-color: var(--accent); color: #fff;`
- Успешная кнопка (`.btn.ok`): `background: var(--ok); border-color: var(--ok); color: #fff;`
- Опасная кнопка (`.btn.danger`): цвет текста `--bad`

### Карточки (.card)
- Стиль: `background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 16px; box-shadow: var(--shadow);`

### Поля ввода и формы
- Элементы `textarea`, `input[type=text]`, `input[type=number]`, `input[type=password]`, `select`: 
  `width: 100%; border: 1px solid var(--line); background: var(--panel); border-radius: 8px; padding: 8px 10px;`

### Бейджи статусов (.badge)
- Инлайн-элементы скругленной формы для отображения статусов проектов и задач:
  `display: inline-flex; align-items: center; gap: 4px; padding: 1px 8px; border-radius: 999px; font-size: 12px; white-space: nowrap; background: var(--panel2); color: var(--muted);`
