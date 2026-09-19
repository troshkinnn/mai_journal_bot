from aiogram.fsm.state import State, StatesGroup


class AddMaterial(StatesGroup):
    choosing_subject = State()
    entering_title = State()
    entering_content = State()  # файл или ссылка
