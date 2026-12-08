"""Единое описание бланка, с которым работает система (сейчас — Форма-15, лицевая сторона «Заказ-наряд»).

Раньше имена полей, зоны листа и имена файлов промптов жили копиями в ocr_service, dataset_service, postprocess,
validation_service и скриптах. Теперь они здесь; смена формы — правка этого файла, промпта и шаблона разметки.

Оборот Формы-15 («Акт о приеме выполненных работ») — вторая схема того же листа (BACK_*): свой промпт, своя разметка
в labels_back, но одна модель и один датасет. Прежний `/process-act` принимает только лицевую сторону;
оборот передаётся через `/v2/process-act` как страница `side=back`.
Форма-13 выведена из работы (решение владельца 13.11.2026): её разметка остаётся на диске как архив,
но в датасет не попадает, потому что отбор идёт по SCHEMA_VERSION.
"""
from __future__ import annotations

SCHEMA_VERSION = "form15_order_front_v1"
FORM_DEFAULTS = {"act_type": "service_order", "form_kind": "order_form15", "form_number": "15"}
FORM_LABEL = "Форма-15. Заказ-наряд"

# Имена в stage1_demo/prompts и dataset
PROMPT_NAME = "form15_order_front_prompt.txt"
VERIFY_PROMPT_NAME = "form15_verify_prompt.txt"
LABEL_TEMPLATE_NAME = "template_form15_order_front.json"
DATASET_NAME = "form15_order_front"
DATASET_VAL_NAME = "form15_order_front_val"

# Поля целевой схемы (без служебных). Порядок = порядок в JSON, который учится выдавать модель.
TARGET_FIELDS = [
    "act_number", "contract_number", "contract_date", "city", "date",
    "client", "object_number", "contact_phone", "address",
    "customer_person_name", "executor_org", "executor_person_name",
    "items", "grand_total",
    "executor_name", "executor_signature_present", "customer_name", "customer_signature_present", "stamp_present",
]
BOOL_FIELDS = ("executor_signature_present", "customer_signature_present", "stamp_present")
# Текстовые поля, в которых чинится латиница внутри русских слов
TEXT_FIELDS = ("client", "address", "city", "customer_person_name", "executor_org", "executor_person_name",
               "executor_name", "customer_name")
LIST_FIELDS: tuple = ()  # флажков на лицевой стороне нет
DATE_FIELDS = ("date", "contract_date")
# На бланке номера пишутся без печатных префиксов (в Форме-13 были «СЗ»/«ОБ»): дописывать нечего
NUMBER_PREFIXES = False

# Зоны листа (доли высоты выровненного книжного листа) для зонных проходов OCR.
# Измерено на 22 актах new_act: шапка до рамки исполнителя ≈ 0.40, таблица 0.40–0.72, подписи ниже 0.72.
REGIONS = {
    "header": {
        "box": (0.0, 0.0, 1.0, 0.42),
        "fields": ["act_number", "contract_number", "contract_date", "city", "date", "client", "object_number",
                   "contact_phone", "address", "customer_person_name", "executor_org", "executor_person_name"],
        "prompt": "Распознай только шапку бланка: номер заказ-наряда, договор и его дату, город, дату, заказчика, "
                  "номер объекта, телефон, адрес, исполнителя и представителей сторон.",
    },
    "table": {
        "box": (0.0, 0.38, 1.0, 0.74),
        "fields": ["items", "grand_total"],
        "prompt": "Распознай только таблицу товаров/работ и итог. Не вычисляй числа.",
    },
    "footer": {
        "box": (0.0, 0.70, 1.0, 1.0),
        "fields": ["executor_name", "executor_signature_present", "customer_name", "customer_signature_present",
                   "stamp_present"],
        "prompt": "Распознай только нижний блок: ФИО исполнителя и заказчика, подписи и печати. Подпись не является ФИО.",
    },
}
# В режиме «только зоны» строка «Итого» нередко лежит ниже границы зоны таблицы — расширяем её
ZONES_ONLY_BOXES = {"table": (0.0, 0.38, 1.0, 0.82)}

# Имена, под которыми модель иногда возвращает поля (значения при этом, как правило, верные)
KEY_ALIASES: dict[str, list[str]] = {
    "act_type": ["act_type", "document_type"],
    "form_kind": ["form_kind"],
    "form_number": ["form_number"],
    "act_number": ["act_number", "order_number", "document_id", "document_number"],
    "contract_number": ["contract_number", "agreement_number"],
    "contract_date": ["contract_date", "agreement_date"],
    "city": ["city"],
    "date": ["date", "document_date"],
    "client": ["client", "client_name", "company_name", "customer"],
    "object_number": ["object_number", "object_id"],
    "contact_phone": ["contact_phone", "phone"],
    "address": ["address", "client_address", "object_address"],
    "customer_person_name": ["customer_person_name", "client_representative_fio", "client_representative_name"],
    "executor_org": ["executor_org", "contractor", "contractor_name"],
    "executor_person_name": ["executor_person_name", "contractor_person_name"],
    "items": ["items", "table", "work_items"],
    "grand_total": ["grand_total", "total_amount", "total"],
    "executor_name": ["executor_name", "executor_fio"],
    "executor_signature_present": ["executor_signature_present", "executor_signature"],
    "customer_name": ["customer_name", "client_fio"],
    "customer_signature_present": ["customer_signature_present", "client_signature"],
    "stamp_present": ["stamp_present", "client_stamp", "stamp"],
}

# Обязательные поля для статуса акта (validation_service)
REQUIRED_FIELDS = ["act_number", "date", "client"]

# Подписи полей в сообщениях об ошибках
FIELD_RU = {
    "act_number": "Номер заказ-наряда",
    "contract_number": "Номер договора",
    "contract_date": "Дата договора",
    "city": "Город",
    "date": "Дата",
    "client": "Заказчик",
    "object_number": "Номер объекта",
    "contact_phone": "Контактный телефон",
    "address": "Адрес объекта",
    "customer_person_name": "Заказчик в лице",
    "executor_org": "Исполнитель",
    "executor_person_name": "Исполнитель в лице",
    "items": "Таблица работ",
    "grand_total": "Итого",
    "customer_name": "ФИО заказчика",
    "executor_name": "ФИО исполнителя",
}

# ── Оборот листа: «Акт о приеме выполненных работ» ───────────────────────────────────────────────
BACK_SCHEMA_VERSION = "form15_acceptance_back_v1"
BACK_FORM_DEFAULTS = {"act_type": "service_acceptance", "form_kind": "acceptance_form15", "form_number": "15"}
BACK_FORM_LABEL = "Форма-15. Акт о приеме выполненных работ"
BACK_PROMPT_NAME = "form15_acceptance_back_prompt.txt"
BACK_LABEL_TEMPLATE_NAME = "template_form15_acceptance_back.json"

# Порядок как на бланке сверху вниз. cost_rub и cost_kop — как написано (цифрами или прописью), строкой.
BACK_TARGET_FIELDS = [
    "act_date", "executor_org", "client", "passport_series", "passport_number",
    "order_number", "order_date", "contract_number", "contract_date", "cost_rub", "cost_kop",
    "defects_detected", "defects_text", "warranty",
    "executor_name", "executor_signature_present", "customer_name", "customer_signature_present",
    "terms_contract_number", "terms_contract_date", "terms_customer_name", "terms_customer_signature_present",
    "stamp_present",
]
BACK_BOOL_FIELDS = ("defects_detected", "warranty", "executor_signature_present", "customer_signature_present",
                    "terms_customer_signature_present", "stamp_present")
BACK_TEXT_FIELDS = ("executor_org", "client", "defects_text", "executor_name", "customer_name", "terms_customer_name")
BACK_DATE_FIELDS = ("act_date", "order_date", "contract_date", "terms_contract_date")
BACK_FIELD_RU = {
    "act_date": "Дата акта",
    "executor_org": "Исполнитель (Подрядчик)",
    "client": "Заказчик",
    "passport_series": "Паспорт: серия",
    "passport_number": "Паспорт: номер",
    "order_number": "Заказ-наряд №",
    "order_date": "Дата заказ-наряда",
    "contract_number": "Договор №",
    "contract_date": "Дата договора",
    "cost_rub": "Стоимость работ, руб.",
    "cost_kop": "Стоимость работ, коп.",
    "defects_detected": "Недостатки выявлены",
    "defects_text": "Описание недостатков",
    "warranty": "Гарантия",
    "executor_name": "Работы сдал: ФИО",
    "executor_signature_present": "Работы сдал: подпись",
    "customer_name": "Работы принял: ФИО",
    "customer_signature_present": "Работы принял: подпись",
    "terms_contract_number": "Общие условия: договор №",
    "terms_contract_date": "Общие условия: дата договора",
    "terms_customer_name": "«Ознакомлен и согласен»: ФИО заказчика",
    "terms_customer_signature_present": "«Ознакомлен и согласен»: подпись",
    "stamp_present": "Печать (хотя бы одна)",
}

# Веса полей в оценке уверенности (confidence_service)
FIELD_WEIGHTS: dict[str, float] = {
    "act_number": 3.0,
    "date": 2.0,
    "client": 2.0,
    "items": 2.0,
    "object_number": 1.5,
    "address": 1.0,
    "grand_total": 1.5,
    "customer_person_name": 0.5,
    "executor_name": 1.0,
    "customer_name": 1.0,
    "contract_number": 0.5,
}
