// Общие словари для отображения на русском языке

export const STATUS_RU = {
  ACCEPTED: 'Принят',
  RECOGNIZED: 'Распознан',
  PENDING_REVIEW: 'На проверке',
  REJECTED: 'Требует исправления',
  ERROR: 'Ошибка',
}

export const STATUS_COLORS = {
  ACCEPTED: 'bg-green-900/40 text-green-400',
  RECOGNIZED: 'bg-sky-900/40 text-sky-400',
  PENDING_REVIEW: 'bg-yellow-900/40 text-yellow-400',
  REJECTED: 'bg-red-900/40 text-red-400',
  ERROR: 'bg-orange-900/40 text-orange-400',
}

export const ACT_TYPE_RU = {
  service_delta: 'Сервисный акт ДК (Дельта)',
  service_rustelecom: 'Сервисный акт (Ростелеком)',
  reglament_delta: 'Регламентный акт ДК (Дельта)',
  reglament_rustelecom: 'Регламентный акт (Ростелеком)',
}

export function statusRu(status) {
  return STATUS_RU[status] || status || '—'
}

export function statusColor(status) {
  return STATUS_COLORS[status] || 'bg-gray-800 text-gray-400'
}

export function actTypeRu(actType) {
  return ACT_TYPE_RU[actType] || actType || '—'
}
