import datetime

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from common.access import is_group_representative
from common.texts import get_text
from db.queries import add_study_event, get_subjects, get_upcoming_events, get_user_groups
from kbds.inline_kbds import back_to_main_kbds, get_inline_btns, subjects_list_kbds
from states.events import AddEvent

events_router = Router()

EVENT_TYPE_LABELS = {
    "exam": "Экзамен",
    "test": "Зачёт",
    "kr": "Контрольная работа",
    "rgr": "РГР",
    "other": "Другое",
}


@events_router.callback_query(F.data == "menu:events")
async def show_upcoming_events(callback: CallbackQuery, session):
    memberships = await get_user_groups(session, callback.from_user.id)
    if not memberships:
        await callback.answer(get_text("no_group"), show_alert=True)
        return

    events = await get_upcoming_events(session, memberships[0].group_id)

    if not events:
        text = get_text("events_empty")
    else:
        lines = [get_text("events_list_title")]
        for e in events:
            label = EVENT_TYPE_LABELS.get(e.event_type, e.event_type)
            lines.append(f"• {e.date.strftime('%d.%m')} — {label}: {e.title}")
        text = "\n".join(lines)

    await callback.message.edit_text(text, reply_markup=back_to_main_kbds())
    await callback.answer()


@events_router.callback_query(F.data == "add:event")
async def start_add_event(callback: CallbackQuery, session, state: FSMContext):
    memberships = await get_user_groups(session, callback.from_user.id)
    if not memberships:
        await callback.answer(get_text("no_group"), show_alert=True)
        return

    group_id = memberships[0].group_id
    if not await is_group_representative(session, callback.from_user.id, group_id):
        await callback.answer(get_text("access_denied_representative"), show_alert=True)
        return

    subjects = await get_subjects(session, group_id)
    await state.update_data(group_id=group_id)
    await callback.message.edit_text(
        "Выбери предмет:", reply_markup=subjects_list_kbds(subjects, prefix="event_subject")
    )
    await state.set_state(AddEvent.choosing_subject)
    await callback.answer()


@events_router.callback_query(AddEvent.choosing_subject, F.data.startswith("event_subject:"))
async def choose_event_subject(callback: CallbackQuery, state: FSMContext):
    subject_id = int(callback.data.split(":")[1])
    await state.update_data(subject_id=subject_id)

    btns = {label: f"event_type:{key}" for key, label in EVENT_TYPE_LABELS.items()}
    await callback.message.edit_text(
        "Тип контрольной точки:", reply_markup=get_inline_btns(btns=btns, sizes=(2, 2, 1))
    )
    await state.set_state(AddEvent.choosing_type)
    await callback.answer()


@events_router.callback_query(AddEvent.choosing_type, F.data.startswith("event_type:"))
async def choose_event_type(callback: CallbackQuery, state: FSMContext):
    event_type = callback.data.split(":")[1]
    await state.update_data(event_type=event_type)
    await callback.message.edit_text("Название/тема (напр. «КР №2 по мат. анализу»):")
    await state.set_state(AddEvent.entering_title)
    await callback.answer()


@events_router.message(AddEvent.entering_title)
async def enter_event_title(message: Message, state: FSMContext):
    await state.update_data(title=message.text)
    await message.answer("Дата в формате ДД.ММ:")
    await state.set_state(AddEvent.entering_date)


@events_router.message(AddEvent.entering_date)
async def enter_event_date(message: Message, state: FSMContext, session):
    try:
        day, month = map(int, message.text.strip().split("."))
        today = datetime.date.today()
        year = today.year if (month, day) >= (today.month, today.day) else today.year + 1
        event_date = datetime.date(year, month, day)
    except ValueError:
        await message.answer("Неверный формат. Пример: 25.12")
        return

    data = await state.get_data()
    await add_study_event(
        session,
        group_id=data["group_id"],
        subject_id=data["subject_id"],
        title=data["title"],
        date=event_date,
        created_by=message.from_user.id,
        event_type=data["event_type"],
    )
    await message.answer("✅ Контрольная точка добавлена.")
    await state.clear()
