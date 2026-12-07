// Число из поля формы. Пустое → null; запятая как разделитель допускается.
// keepInvalid: нечисловой ввод вернуть как есть (разметка — пусть проверит сервер), иначе null.
export function numOrNull(v, { keepInvalid = false } = {}) {
  if (v === '' || v === null || v === undefined) return null
  const n = Number(String(v).replace(',', '.'))
  return Number.isNaN(n) ? (keepInvalid ? v : null) : n
}
