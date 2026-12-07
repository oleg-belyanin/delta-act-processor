# frontend (React/Vite)

- `src/api/client.js` — единственная точка HTTP: `request()` с базой `/api`, Bearer-токен из `localStorage['act_token']`, таймаут 30 с, `AuthError` на 401 + глобальный `setUnauthorizedHandler`. Новые вызовы API добавлять сюда
- `src/pages/*.jsx` — страницы (ActsTable, ActDetail, LabelingPage, FinetuningPanel, Settings, аналитика); `components/` — Layout, ProtectedRoute, ZoomModal; `contexts/` — AuthContext, ThemeContext
- Роутинг: react-router-dom v6 в `App.jsx`; графики — chart.js/react-chartjs-2; стили — Tailwind + `theme.css`
- Dev proxy (`vite.config.js`): `/api` → :8000 с отрезанием префикса, `/process-act`, `/static`
- Чистый JS/JSX, без TypeScript и без тестов/линтера
