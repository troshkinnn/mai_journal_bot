import datetime

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from common.access import is_group_representative
from common.texts import get_text
from db.queries import add_homework, get_active_homeworks, get_subjects, get_user_groups
from kbds.inline_kbds import back_to_main_kbds, subjects_list_kbds
from states.homework import AddHomework

homework_router = Router()


@homework_router.callback_query(F.data == "menu:homework")
async def show_homework_list(callback: CallbackQuery, session):
    memberships = await get_user_groups(session, callback.from_user.id)
    if not memberships:
        await callback.answer(get_text("no_group"), show_alert=True)
        return

    group_id = memberships[0].group_id
    homeworks = await get_active_homeworks(session, group_id)

    if not homeworks:
        text = get_text("homework_empty")
    else:
        lines = [get_text("homework_list_title")]
        for hw in homeworks:
            deadline = hw.deadline.strftime("%d.%m") if hw.deadline else "без дедлайна"
            lines.append(f"• {hw.text}  (до {deadline})")
        text = "\n".join(lines)

    await callback.message.edit_text(text, reply_markup=back_to_main_kbds())
    await callback.answer()


@homework_router.callback_query(F.data == "add:homework")
async def start_add_homework(callback: CallbackQuery, session, state: FSMContext):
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
        "Выбери предмет:", reply_markup=subjects_list_kbds(subjects, prefix="hw_subject")
    )
    await state.set_state(AddHomework.choosing_subject)
    await callback.answer()


@homework_router.callback_query(AddHomework.choosing_subject, F.data.startswith("hw_subject:"))
async def choose_homework_subject(callback: CallbackQuery, state: FSMContext):
    subject_id = int(callback.data.split(":")[1])
    await state.update_data(subject_id=subject_id)
    await callback.message.edit_text("Напиши текст домашнего задания:")
    await state.set_state(AddHomework.entering_text)
    await callback.answer()


@homework_router.message(AddHomework.entering_text)
async def enter_homework_text(message: Message, state: FSMContext):
    await state.update_data(text=message.text)
    await message.answer("Укажи дедлайн в формате ДД.ММ или напиши «-», если без дедлайна:")
    await state.set_state(AddHomework.entering_deadline)


@homework_router.message(AddHomework.entering_deadline)
async def enter_homework_deadline(message: Message, state: FSMContext, session):
    data = await state.get_data()
    deadline = None

    if message.text.strip() != "-":
        try:
            day, month = map(int, message.text.strip().split("."))
            today = datetime.date.today()
            deadline = datetime.date(today.year, month, day)
        except ValueError:
            await message.answer("Неверный формат. Пример: 25.12 или «-»")
            return

    await add_homework(
        session,
        group_id=data["group_id"],
        subject_id=data["subject_id"],
        text=data["text"],
        created_by=message.from_user.id,
        deadline=deadline,
    )
    await message.answer("✅ Домашнее задание добавлено.")
    await state.clear()
