from aiogram import F, Router
from aiogram.types import CallbackQuery

from common.texts import get_text
from db.queries import get_subjects, get_user_groups
from kbds.inline_kbds import back_to_main_kbds

subjects_router = Router()


@subjects_router.callback_query(F.data == "menu:subjects")
async def show_subjects_info(callback: CallbackQuery, session):
    memberships = await get_user_groups(session, callback.from_user.id)
    if not memberships:
        await callback.answer(get_text("no_group"), show_alert=True)
        return

    subjects = await get_subjects(session, memberships[0].group_id)

    if not subjects:
        text = "Предметы пока не добавлены."
    else:
        lines = ["👨‍🏫 Преподаватели и кабинеты:"]
        for s in subjects:
            teacher = s.teacher_name or "не указан"
            room = s.room or "не указан"
            lines.append(f"• <b>{s.name}</b> — {teacher}, каб. {room}")
        text = "\n".join(lines)

    await callback.message.edit_text(text, reply_markup=back_to_main_kbds())
    await callback.answer()
