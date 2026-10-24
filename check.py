import re
from bs4 import BeautifulSoup

h = open('debug_page.html', encoding='utf-8').read()
soup = BeautifulSoup(h, 'html.parser')

print('=== ЗАГОЛОВОК СТРАНИЦЫ ===')
print(soup.title.get_text() if soup.title else 'Нет')
print('Размер HTML:', len(h), 'байт')

print('\n=== НАЙДЕННЫЕ CSS-КЛАССЫ ===')
classes = set()
for tag in soup.find_all(True):
    for c in tag.get('class', []):
        classes.add(c)
print(sorted([c for c in classes if any(k in c.lower() for k in ['sc', 'sched', 'table', 'day', 'item', 'col', 'row', 'card', 'lesson'])]))

print('\n=== БЛОКИ С ДАТАМИ И ДНЯМИ ===')
found_days = 0
for tag in soup.find_all(['div', 'span', 'h3', 'h4', 'h5', 'p', 'th']):
    txt = tag.get_text(' ', strip=True)
    if any(d in txt for d in ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб']):
        if len(txt) < 45:
            print(f'<{tag.name} class="{tag.get("class")}"> {txt}')
            found_days += 1
            if found_days >= 6:
                break

print('\n=== БЛОКИ С ПАРАМИ И ВРЕМЕНЕМ ===')
found_lessons = 0
for tag in soup.find_all(['div', 'tr', 'li', 'p']):
    txt = tag.get_text(' ', strip=True)
    if re.search(r'\d{1,2}:\d{2}', txt) and 15 < len(txt) < 180:
        # Проверяем, что внутри нет ещё одного такого же контейнера (берем самый точный блок)
        children_with_time = [c for c in tag.find_all(['div', 'tr', 'li', 'p']) if re.search(r'\d{1,2}:\d{2}', c.get_text()) and 15 < len(c.get_text(' ', strip=True)) < 180]
        if not children_with_time:
            print(f'<{tag.name} class="{tag.get("class")}"> {txt}')
            found_lessons += 1
            if found_lessons >= 4:
                break
