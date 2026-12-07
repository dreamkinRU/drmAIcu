import { memo, useEffect, useMemo, useState } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkBreaks from 'remark-breaks';
import { MDFile } from '../../types';
import { listMdDocs } from '../../services/api';
import { mdFiles } from '../../utils/constants';

// Явные стили заголовков (как на GitHub): чистая иерархия размеров и подчёркивания у h1/h2.
// заголовки не зависят от prose-плагина.
function nodeText(node: unknown): string {
  if (node == null || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(nodeText).join('');
  if (typeof node === 'object' && 'props' in node) {
    return nodeText((node as { props?: { children?: unknown } }).props?.children);
  }
  return '';
}

function slugify(text: string): string {
  return text
    .toLowerCase()
    .trim()
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[*_`~]/g, '')
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-+|-+$/g, '');
}

const mdComponents: Components = {
  h1: ({ children }) => (
    <h1 id={slugify(nodeText(children))} className="text-3xl font-bold text-white mt-0 mb-4 pb-2 border-b border-gray-600 scroll-mt-4">{children}</h1>
  ),
  h2: ({ children }) => (
    <h2 id={slugify(nodeText(children))} className="text-2xl font-bold text-white mt-8 mb-4 pb-2 border-b border-gray-600 scroll-mt-4">{children}</h2>
  ),
  h3: ({ children }) => (
    <h3 id={slugify(nodeText(children))} className="text-xl font-semibold text-white mt-6 mb-3 scroll-mt-4">{children}</h3>
  ),
  h4: ({ children }) => <h4 className="text-lg font-semibold text-white mt-6 mb-3">{children}</h4>,
  h5: ({ children }) => <h5 className="text-base font-semibold text-white mt-6 mb-3">{children}</h5>,
  h6: ({ children }) => <h6 className="text-sm font-semibold text-gray-300 mt-6 mb-3">{children}</h6>,
};

// Прогрессивный рендер: большой MD (CHANGELOG 260+ КБ) react-markdown парсит целиком в main thread и
// фризит UI на секунды. Делим документ на чанки по границам блоков "\n\n" (таблицы/код не режутся) и
// дорисовываем по одному чанку за кадр — первый экран виден сразу, остальное догружается без фризов.
const MD_CHUNK_MAX_LINES = 120;

function splitMdChunks(src: string): string[] {
  if (!src) return [];
  const blocks = src.split(/\r?\n[ \t]*\r?\n/);
  const chunks: string[] = [];
  let cur: string[] = [];
  let curLines = 0;
  for (const b of blocks) {
    const n = b.length === 0 ? 1 : b.split('\n').length;
    if (cur.length > 0 && curLines + n > MD_CHUNK_MAX_LINES) {
      chunks.push(cur.join('\n\n'));
      cur = [];
      curLines = 0;
    }
    cur.push(b);
    curLines += n;
  }
  if (cur.length > 0) chunks.push(cur.join('\n\n'));  return chunks;
}

const MdChunk = memo(function MdChunk({ source }: { source: string }) {
  return <ReactMarkdown remarkPlugins={[remarkBreaks]} components={mdComponents}>{source}</ReactMarkdown>;
});

// Метка кнопки/списка: docs/ARCHITECTURE.md → ARCHITECTURE.md, корневой файл (README.md) → /README.md.
function mdButtonLabel(name: string): string {
  if (name.startsWith('docs/')) return name.slice('docs/'.length);
  return '/' + name;
}

type ViewMode = 'preview' | 'edit';

// Размер шрифта содержимого (px). По умолчанию 15. Значение хранится в localStorage
// и применяется inline-стилем НЕПОСРЕДСТВЕННО на .prose-контейнер — иначе класс .prose
// (font-size: 1rem) перебивает унаследованный размер и регулятор «не работает».
const FONT_STORAGE_KEY = 'drmAIcu.md.fontPx';
export const MD_FONT_OPTIONS = [13, 14, 15, 16, 17, 18, 20];
const DEFAULT_FONT_PX = 15;

const RECENT_STORAGE_KEY = 'drmAIcu.md.recent';
const MAX_RECENT = 5;
const IMPORTANT_DOCS = ['README.md', 'ARCHITECTURE.md', 'USER_GUIDE.md', 'CHANGELOG.md', 'ROADMAP_CONSOLIDATED.md'];

function loadRecent(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_STORAGE_KEY) || '[]');
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

function saveRecent(list: string[]) {
  try { localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(list.slice(0, MAX_RECENT))); } catch { /* нет localStorage */ }
}

function loadFontPx(): number {
  try {
    const v = parseInt(localStorage.getItem(FONT_STORAGE_KEY) || '', 10);
    if (MD_FONT_OPTIONS.includes(v)) return v;
  } catch { /* нет localStorage — берём умолчание */ }
  return DEFAULT_FONT_PX;
}

function saveFontPx(px: number) {
  try { localStorage.setItem(FONT_STORAGE_KEY, String(px)); } catch { /* только в памяти */ }
}

interface MDTabProps {
  selectedMDFile: MDFile | null;
  mdContent: string;
  setMdContent: (value: string) => void;
  mdFileExists: boolean;
  loadRealMDFile: (file: MDFile) => void;
  saveRealMDFile: () => void;
}

export default function MDTab({
  selectedMDFile, mdContent, setMdContent, mdFileExists,
  loadRealMDFile, saveRealMDFile,
}: MDTabProps) {
  const [view, setView] = useState<ViewMode>('preview');
  const [fontPx, setFontPx] = useState<number>(loadFontPx);
  // R-168 (v3.19.23): список документов грузим с бэкенда (GET /api/docs/list — все *.md из корня и docs/);
  // статичный mdFiles — только fallback, если API недоступен.
  const [docList, setDocList] = useState<MDFile[]>(mdFiles);
  const [query, setQuery] = useState('');
  const [recent, setRecent] = useState<string[]>(loadRecent);

  const openDoc = (file: MDFile) => {
    loadRealMDFile(file);
    setRecent(prev => {
      const next = [file.name, ...prev.filter(n => n !== file.name)].slice(0, MAX_RECENT);
      saveRecent(next);
      return next;
    });
  };

  useEffect(() => {
    let alive = true;
    listMdDocs().then(docs => { if (alive && docs.length) setDocList(docs); });
    return () => { alive = false; };
  }, []);

  // По умолчанию открываем README.md, если ничего не выбрано.
  useEffect(() => {
    if (!selectedMDFile) {
      const def = docList.find(f => f.name === 'README.md') || docList[0];
      if (def) openDoc(def);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedMDFile, docList]);

  // При смене файла — всегда возвращаемся в режим просмотра.
  useEffect(() => { setView('preview'); }, [selectedMDFile?.name]);

  const applyFont = (px: number) => {
    const clamped = Math.min(MD_FONT_OPTIONS[MD_FONT_OPTIONS.length - 1], Math.max(MD_FONT_OPTIONS[0], px));
    setFontPx(clamped);
    saveFontPx(clamped);
  };

  const fontStyle = useMemo(() => ({ fontSize: fontPx }), [fontPx]);

  const q = query.trim().toLowerCase();
  const filtered = useMemo(
    () => docList.filter(f => !q || f.name.toLowerCase().includes(q) || (f.title || '').toLowerCase().includes(q) || f.description.toLowerCase().includes(q)),
    [docList, q]
  );
  const important = useMemo(() => filtered.filter(f => !f.deprecated && IMPORTANT_DOCS.includes(f.name)), [filtered]);
  const deprecated = useMemo(() => filtered.filter(f => f.deprecated), [filtered]);
  const regular = useMemo(() => filtered.filter(f => !f.deprecated && !IMPORTANT_DOCS.includes(f.name)), [filtered]);
  const groups = useMemo<[string, MDFile[]][]>(() => {
    if (q) return filtered.length ? [['Результаты поиска', filtered]] : [];
    const g: [string, MDFile[]][] = [];
    if (regular.length) g.push(['Начало', regular]);
    if (important.length) g.push(['Важные', important]);
    if (deprecated.length) g.push(['Устаревшие', deprecated]);
    return g;
  }, [q, filtered, regular, important, deprecated]);
  const parsed = useMemo(() => {
    const headings: { level: number; text: string; id: string }[] = [];
    const lines = mdContent.split('\n');
    for (const line of lines) {
      const m = /^(#{1,3})\s+(.+?)\s*#*\s*$/.exec(line.trim());
      if (m) {
        const text = m[2].replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/[*_`~]/g, '');
        headings.push({ level: m[1].length, text, id: slugify(text) });
      }
    }
    return { headings, lineCount: lines.length, chunks: splitMdChunks(mdContent) };
  }, [mdContent]);
  const headings = parsed.headings;
  const chunks = parsed.chunks;
  // Прогрессивное появление чанков: по одному за кадр, пока не дорендерим весь документ.
  const [visible, setVisible] = useState(chunks.length);
  useEffect(() => {
    if (chunks.length <= 2) {
      setVisible(chunks.length);
      return;
    }
    setVisible(1);
    let i = 1;
    let raf = 0;
    const step = () => {
      i += 1;
      if (i >= chunks.length) {
        setVisible(chunks.length);
        return;
      }
      setVisible(i);
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [chunks]);
  const showToc = view === 'preview' && headings.length > 0;

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div>
          <h2 className="text-2xl font-bold">📝 Документация</h2>
          <p className="text-xs text-gray-500 mt-1" title="Слева — все MD-документы проекта (корень + docs/, список загружается с диска через /api/docs/list) с названием и кратким описанием. Справа — выбранный документ. По умолчанию открыт README.md.">
            ℹ️ Слева все MD-документы проекта (корень + docs/), справа — текст. По умолчанию открыт README.md. Размер шрифта — A−/A+ или списком сверху.
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <div className="relative" title="Поиск по имени, заголовку и описанию документа">
            <span className="absolute left-2 top-1/2 -translate-y-1/2 text-xs text-gray-500">🔍</span>
            <input
              value={query}
              onChange={e => setQuery(e.target.value)}
              placeholder="Поиск по документации..."
              className="pl-7 pr-2 py-1 w-52 rounded-lg bg-gray-800/50 border border-gray-700 text-xs text-gray-200 outline-none focus:border-emerald-500/60"
            />
          </div>
          <span className="text-xs text-gray-500">A</span>
          <button
            type="button"
            onClick={() => applyFont(fontPx - 1)}
            disabled={fontPx <= MD_FONT_OPTIONS[0]}
            className="px-2 py-1 rounded-lg bg-gray-800 border border-gray-700 text-gray-300 text-xs font-bold disabled:opacity-40 hover:border-cyan-500/60"
            title="Уменьшить шрифт"
          >
            A−
          </button>
          <select
            value={fontPx}
            onChange={e => applyFont(parseInt(e.target.value, 10))}
            title="Размер шрифта содержимого"
            className="bg-gray-800/50 border border-gray-700 rounded-lg px-2 py-1 text-xs text-gray-300 outline-none focus:border-cyan-500/60"
          >
            {MD_FONT_OPTIONS.map(px => (
              <option key={px} value={px}>{px} px</option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => applyFont(fontPx + 1)}
            disabled={fontPx >= MD_FONT_OPTIONS[MD_FONT_OPTIONS.length - 1]}
            className="px-2 py-1 rounded-lg bg-gray-800 border border-gray-700 text-gray-300 text-xs font-bold disabled:opacity-40 hover:border-cyan-500/60"
            title="Увеличить шрифт"
          >
            A+
          </button>
          <div className="flex rounded-lg overflow-hidden border border-gray-700">
            <button
              type="button"
              onClick={() => setView('preview')}
              title="Предпросмотр (рендер Markdown)"
              className={`px-3 py-1 text-xs font-semibold transition-all ${
                view === 'preview' ? 'bg-cyan-500/15 text-cyan-300' : 'bg-gray-800/50 text-gray-300 hover:bg-gray-700/50'
              }`}
            >
              👁 Просмотр
            </button>
            <button
              type="button"
              onClick={() => setView('edit')}
              title="Редактор (исходный Markdown)"
              className={`px-3 py-1 text-xs font-semibold transition-all ${
                view === 'edit' ? 'bg-cyan-500/15 text-cyan-300' : 'bg-gray-800/50 text-gray-300 hover:bg-gray-700/50'
              }`}
            >
              ✏️ Редактор
            </button>
          </div>
          <button
            onClick={saveRealMDFile}
            title="Сохранить изменения в файл на диске"
            className="px-3 py-1 rounded-lg bg-emerald-500 hover:bg-emerald-600 text-white text-xs font-bold"
          >
            💾 Сохранить
          </button>
        </div>
      </div>

      {recent.length > 0 && (
        <div className="flex items-center gap-2 flex-wrap">
          <span className="text-xs text-gray-500">Недавние:</span>
          {recent.map(name => {
            const f = docList.find(d => d.name === name);
            return f ? (
              <button
                key={name}
                onClick={() => openDoc(f)}
                className={`px-2.5 py-1 rounded-full border text-[11px] transition-all ${
                  selectedMDFile?.name === name
                    ? 'border-emerald-500/60 bg-emerald-500/10 text-emerald-300'
                    : 'border-gray-700 bg-gray-800/50 text-gray-300 hover:border-gray-500'
                }`}
              >
                {mdButtonLabel(name)}
              </button>
            ) : null;
          })}
        </div>
      )}

      <div className={showToc ? 'grid lg:grid-cols-[240px_minmax(0,1fr)] xl:grid-cols-[240px_minmax(0,1fr)_200px] gap-4 items-start' : 'grid lg:grid-cols-[240px_minmax(0,1fr)] gap-4 items-start'}>
        {/* Левый список документов */}
        <div className="rounded-xl border border-gray-700 bg-gray-900/50 p-2 space-y-1 max-h-[70vh] overflow-y-auto">
          {groups.length === 0 && (
            <div className="px-3 py-6 text-xs text-gray-500 text-center">Ничего не найдено</div>
          )}
          {groups.map(([label, files]) => (
            <div key={label}>
              <div className="px-3 pt-2 pb-1 text-[10px] font-bold uppercase tracking-wider text-gray-500">{label}</div>
              {files.map(file => (
                <button
                  key={file.name}
                  onClick={() => openDoc(file)}
                  title={file.name}
                  className={`w-full rounded-lg px-3 py-2 text-left transition-all border ${
                    selectedMDFile?.name === file.name
                      ? 'border-emerald-500/50 bg-emerald-500/10'
                      : 'border-transparent hover:bg-gray-800/60'
                  }`}
                >
                  <div
                    className={`font-bold text-sm leading-tight truncate ${file.deprecated ? 'text-gray-500 line-through' : 'text-white'}`}
                    title={file.title ? file.name + ' — ' + file.title : file.name}
                  >
                    {mdButtonLabel(file.name)}
                  </div>
                  <div className="text-[11px] leading-snug text-gray-400 line-clamp-2">
                    {file.deprecated ? 'устарел — см. ROADMAP_CONSOLIDATED.md' : (file.description || mdButtonLabel(file.name))}
                  </div>
                </button>
              ))}
            </div>
          ))}
        </div>

        {/* Правая область: выбранный документ */}
        <div className="rounded-xl border border-gray-700 bg-gray-900/50 p-5 min-h-[50vh]">
          {selectedMDFile ? (
            <>
              <div className="flex justify-between items-center gap-3 mb-3 flex-wrap">
                <h3 className="text-lg font-bold text-gray-300" title={selectedMDFile.name}>
                  📄 {mdButtonLabel(selectedMDFile.name)}
                  <span className="ml-2 text-xs font-mono text-gray-500 font-normal">{selectedMDFile.name}</span>
                </h3>
              </div>
              {!mdFileExists && (
                <div className="mb-4 p-3 rounded-lg bg-yellow-500/10 border border-yellow-500/30 text-yellow-400 text-sm">
                  ⚠️ Файл не существует. Напишите содержимое и нажмите «Сохранить».
                </div>
              )}
              {view === 'preview' ? (
                <div
                  className="h-[62vh] overflow-y-auto rounded-lg bg-gray-800 border border-gray-700 px-5 py-4"
                  style={fontStyle}
                >
                  {/* fontSize inline именно на .prose — иначе класс .prose (font-size:1rem) перебивает размер */}
                  <div
                    className="prose prose-invert max-w-none prose-headings:text-white prose-a:text-cyan-300 prose-code:text-emerald-300 prose-pre:bg-gray-900 prose-strong:text-white"
                    style={fontStyle}
                  >
                    {chunks.slice(0, visible).map((c, i) => (
                      <MdChunk key={i} source={c} />
                    ))}
                    {visible < chunks.length && (
                      <div className="py-2 text-xs text-gray-500">Рендер… {visible}/{chunks.length} блоков</div>
                    )}
                  </div>
                </div>
              ) : (
                <textarea
                  value={mdContent}
                  onChange={(e) => setMdContent(e.target.value)}
                  placeholder="Начните писать…"
                  style={fontStyle}
                  className="w-full h-[62vh] px-4 py-3 rounded-lg bg-gray-800 border border-gray-700 text-white font-mono focus:border-emerald-500 focus:outline-none resize-none"
                />
              )}
              <div className="mt-2 text-xs text-gray-500">
                Символов: {mdContent.length} | Строк: {parsed.lineCount} | Шрифт: {fontPx}px
              </div>
            </>
          ) : (
            <div className="text-center py-16 text-gray-500">⏳ Загрузка README.md…</div>
          )}
        </div>
        {showToc && (
          <div className="hidden xl:block rounded-xl border border-gray-700 bg-gray-900/50 p-3 max-h-[70vh] overflow-y-auto">
            <div className="text-[10px] font-bold uppercase tracking-wider text-gray-500 mb-2">Содержание</div>
            <div className="space-y-0.5">
              {headings.map(h => (
                <button
                  key={h.id + '-' + h.level}
                  onClick={() => document.getElementById(h.id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
                  title={h.text}
                  className={`block w-full text-left text-[11px] truncate rounded-r px-2 py-1 border-l-2 transition-colors hover:text-emerald-300 ${
                    h.level === 1
                      ? 'text-gray-200 font-semibold border-emerald-500/70'
                      : h.level === 2
                        ? 'pl-4 text-gray-400 border-transparent'
                        : 'pl-7 text-gray-500 border-transparent'
                  }`}
                >
                  {h.text}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
