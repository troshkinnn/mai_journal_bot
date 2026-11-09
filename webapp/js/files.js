// files.js: файлы к заданиям и заявкам — отображение, выбор, загрузка, удаление.
// Лимит размера зависит от роли: представители группы до 100 МБ, остальные до 10 МБ (userInfo.max_upload_mb).

const FILE_EXTENSIONS = ['jpg', 'jpeg', 'png', 'gif', 'webp', 'pdf', 'djvu', 'doc', 'docx',
                         'xls', 'xlsx', 'ppt', 'pptx', 'zip', 'rar', '7z', 'txt'];
const FILE_ACCEPT = FILE_EXTENSIONS.map(e => '.' + e).join(',');
const MAX_FILES_PER_ITEM = 10;

function formatFileSize(bytes) {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} КБ`;
    return `${(bytes / 1024 / 1024).toFixed(1).replace('.0', '')} МБ`;
}

function fileExtension(name) {
    const match = /\.([a-z0-9]+)$/i.exec(name || '');
    return match ? match[1].toLowerCase() : '';
}

// Список файлов карточки. canRemove: показывать крестик удаления
function attachmentsHtml(list, { canRemove = false } = {}) {
    if (!list || list.length === 0) return '';
    const items = list.map(a => {
        const isImage = a.content_type.startsWith('image/') && a.content_type !== 'image/vnd.djvu';
        const preview = isImage
            ? `<img class="hw-file-thumb" src="${escapeHtml(a.url)}" alt="" loading="lazy">`
            : `<span class="hw-file-icon">${escapeHtml(fileExtension(a.filename) || 'файл')}</span>`;
        const remove = canRemove
            ? `<button type="button" class="hw-file-remove" data-action="remove-file" data-file-id="${a.id}" aria-label="Удалить файл">✕</button>`
            : '';
        return `
          <div class="hw-file">
            <button type="button" class="hw-file-open" data-action="open-file" data-url="${escapeHtml(a.url)}">
              ${preview}
              <span class="hw-file-name">${escapeHtml(a.filename)}</span>
              <span class="hw-file-size">${formatFileSize(a.size)}</span>
            </button>
            ${remove}
          </div>`;
    }).join('');
    return `<div class="hw-files">${items}</div>`;
}

function openAttachment(url) {
    const absolute = new URL(url, window.location.href).href;
    if (tg?.openLink) tg.openLink(absolute);
    else window.open(absolute, '_blank', 'noopener');
}

// Удаляет файл на сервере, true при успехе
async function deleteAttachmentById(fileId) {
    if (!await askConfirm('Удалить файл?')) return false;
    try {
        const res = await apiFetch(`/api/attachments/${fileId}`, { method: 'DELETE' });
        if (!res.ok) {
            showMessage(await readError(res, 'Не удалось удалить файл'));
            return false;
        }
        showToast('Файл удалён');
        return true;
    } catch (err) {
        showMessage('Сетевая ошибка');
        return false;
    }
}

// Загружает файлы по одному, возвращает список ошибок «имя: причина»
async function uploadFiles(url, files, onProgress = null) {
    const failed = [];
    for (let i = 0; i < files.length; i++) {
        const file = files[i];
        if (onProgress) onProgress(i + 1, files.length);
        const form = new FormData();
        form.append('file', file, file.name);
        try {
            const res = await apiFetch(url, { method: 'POST', body: form });
            if (!res.ok) failed.push(`${file.name}: ${await readError(res, 'ошибка загрузки')}`);
        } catch (e) {
            failed.push(`${file.name}: сетевая ошибка`);
        }
    }
    return failed;
}

// Выбор файлов в форме: проверка формата и размера до отправки, список с крестиками
class FilePicker {
    constructor(prefix) {
        this.prefix = prefix; // hw -> #hwFiles, #hwFilesList, #hwFilesBtn, #hwFilesNote
        this.files = [];
    }

    el(suffix) {
        return document.getElementById(this.prefix + suffix);
    }

    reset() {
        this.files = [];
        const input = this.el('Files');
        input.value = '';
        input.accept = FILE_ACCEPT;
        this.el('FilesNote').textContent = `до ${formatFileSize(maxUploadBytes())}, до ${MAX_FILES_PER_ITEM} шт.`;
        this.render();
    }

    pick(input) {
        const errors = [];
        const limit = maxUploadBytes();
        for (const file of Array.from(input.files || [])) {
            if (this.files.length >= MAX_FILES_PER_ITEM) {
                errors.push(`Можно прикрепить не больше ${MAX_FILES_PER_ITEM} файлов`);
                break;
            }
            if (!FILE_EXTENSIONS.includes(fileExtension(file.name))) {
                errors.push(`${file.name}: такой формат не поддерживается`);
            } else if (file.size > limit) {
                errors.push(`${file.name}: больше ${formatFileSize(limit)}`);
            } else if (file.size === 0) {
                errors.push(`${file.name}: пустой файл`);
            } else {
                this.files.push(file);
            }
        }
        input.value = ''; // чтобы можно было выбрать тот же файл ещё раз
        this.render();
        if (errors.length) showMessage(errors.join('\n'));
    }

    remove(index) {
        this.files.splice(index, 1);
        this.render();
    }

    render() {
        const box = this.el('FilesList');
        box.innerHTML = this.files.map((f, i) => `
          <div class="pending-file">
            <span class="hw-file-name">${escapeHtml(f.name)}</span>
            <span class="hw-file-size">${formatFileSize(f.size)}</span>
            <button type="button" class="hw-file-remove" data-index="${i}" aria-label="Убрать файл">✕</button>
          </div>`).join('');
        box.querySelectorAll('[data-index]').forEach(btn => {
            btn.onclick = () => this.remove(parseInt(btn.dataset.index, 10));
        });
        this.el('FilesBtn').textContent = this.files.length
            ? `📎 Добавить ещё (${this.files.length}/${MAX_FILES_PER_ITEM})`
            : '📎 Прикрепить файлы';
    }
}

const hwPicker = new FilePicker('hw');
const reqPicker = new FilePicker('req');

// Открытие файла по тапу работает в любой карточке приложения
document.addEventListener('click', e => {
    const btn = e.target.closest('[data-action="open-file"]');
    if (btn) openAttachment(btn.dataset.url);
});
