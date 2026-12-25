/**
 * Small, dependency-free Markdown renderer for Agent answers.
 *
 * Security boundary: all source text is HTML-escaped first. The renderer only
 * inserts a fixed allow-list of HTML elements; raw HTML and remote images are
 * never passed through. Links are limited to http(s) and mailto protocols.
 */
function escapeHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function renderInline(source) {
  const codeParts = []
  let text = escapeHtml(source)

  text = text.replace(/`([^`\n]+)`/g, (_match, code) => {
    const marker = `@@COURSE_QA_INLINE_CODE_${codeParts.length}@@`
    codeParts.push(`<code>${code}</code>`)
    return marker
  })

  // Numeric entities occasionally appear in LLM prose. Decode to text, then
  // escape again so encoded HTML can never become markup. Code spans stay literal.
  text = text.replace(/&amp;#(x[0-9a-f]{1,6}|[0-9]{1,7});/gi, (match, value) => {
    const point = /^x/i.test(value) ? Number.parseInt(value.slice(1), 16) : Number(value)
    if (point < 32 || point > 0x10ffff || (point >= 0x7f && point <= 0x9f) ||
        (point >= 0xd800 && point <= 0xdfff)) return match
    return escapeHtml(String.fromCodePoint(point))
  })

  text = text.replace(/\[([^\]]+)\]\(((?:https?:\/\/|mailto:)[^\s)]+)\)/gi, (_match, label, href) => {
    return `<a href="${href}" target="_blank" rel="noopener noreferrer">${label}</a>`
  })
  text = text.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
  text = text.replace(/~~(.+?)~~/g, '<del>$1</del>')
  text = text.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>')

  codeParts.forEach((html, index) => {
    text = text.replace(`@@COURSE_QA_INLINE_CODE_${index}@@`, html)
  })
  return text
}

// Split only on unescaped pipes outside inline code. Outer pipes are optional.
// Treat the separator row as the signature, so ordinary prose with pipes stays prose.
function tableCells(line) {
  const text = line.trim().replace(/\|\\$/, '|')
  const cells = []
  let cell = ''
  let pipes = 0
  let codeFence = 0
  let lastWasPipe = false

  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    lastWasPipe = false
    if (ch === '\\' && text[i + 1] === '|') {
      cell += '|'
      i++
      continue
    }
    if (ch === '`') {
      let end = i + 1
      while (text[end] === '`') end++
      const count = end - i
      if (!codeFence) codeFence = count
      else if (codeFence === count) codeFence = 0
      cell += text.slice(i, end)
      i = end - 1
      continue
    }
    if (ch === '|' && !codeFence) {
      if (i !== 0) cells.push(cell.trim())
      cell = ''
      pipes++
      lastWasPipe = true
    } else {
      cell += ch
    }
  }
  if (!lastWasPipe) cells.push(cell.trim())
  return pipes && cells.length ? cells : null
}

function readTable(lines, start) {
  const header = tableCells(lines[start])
  const separator = tableCells(lines[start + 1] ?? '')
  if (!header || !separator || header.length !== separator.length ||
      !separator.every(cell => /^:?-{3,}:?$/.test(cell))) return null

  const alignments = separator.map(cell =>
    cell.endsWith(':') ? (cell.startsWith(':') ? 'center' : 'right') :
      (cell.startsWith(':') ? 'left' : ''))
  const rows = []
  let end = start + 2
  while (end < lines.length && lines[end].trim()) {
    if (/^\s*(?:```|#{1,6}\s|>|[-*+]\s|\d+[.)]\s)/.test(lines[end])) break
    const cells = tableCells(lines[end])
    if (!cells || cells.length > header.length) break
    rows.push(Array.from({ length: header.length }, (_, i) => cells[i] ?? ''))
    end++
  }
  const renderCells = (cells, tag) => cells.map((cell, i) => {
    // Only fixed alignment values generated above enter attributes.
    const style = alignments[i] ? ` style="text-align:${alignments[i]}"` : ''
    return `<${tag}${style}>${renderInline(cell)}</${tag}>`
  }).join('')
  const head = `<thead><tr>${renderCells(header, 'th')}</tr></thead>`
  const body = `<tbody>${rows.map(row => `<tr>${renderCells(row, 'td')}</tr>`).join('')}</tbody>`
  return { html: `<table>${head}${body}</table>`, end }
}

export function renderMarkdown(source) {
  const lines = String(source ?? '').replace(/\r\n?/g, '\n').split('\n')
  const output = []
  let paragraph = []
  let listType = null
  let codeLines = null
  let quoteLines = []

  const flushParagraph = () => {
    if (!paragraph.length) return
    output.push(`<p>${paragraph.map(renderInline).join('<br>')}</p>`)
    paragraph = []
  }

  const closeList = () => {
    if (listType) {
      output.push(`</${listType}>`)
      listType = null
    }
  }

  const flushQuote = () => {
    if (!quoteLines.length) return
    output.push(`<blockquote><p>${quoteLines.map(renderInline).join('<br>')}</p></blockquote>`)
    quoteLines = []
  }

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]
    const fence = line.match(/^\s*```/)
    if (fence) {
      if (codeLines === null) {
        flushParagraph()
        closeList()
        flushQuote()
        codeLines = []
      } else {
        output.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`)
        codeLines = null
      }
      continue
    }

    if (codeLines !== null) {
      codeLines.push(line)
      continue
    }

    if (!line.trim()) {
      flushParagraph()
      closeList()
      flushQuote()
      continue
    }

    const table = readTable(lines, i)
    if (table) {
      flushParagraph()
      closeList()
      flushQuote()
      output.push(table.html)
      i = table.end - 1
      continue
    }

    const heading = line.match(/^\s*(#{1,6})\s+(.+)$/)
    if (heading) {
      flushParagraph()
      closeList()
      flushQuote()
      const level = heading[1].length
      output.push(`<h${level}>${renderInline(heading[2].trim())}</h${level}>`)
      continue
    }

    if (/^\s*(---+|___+|\*\*\*+)\s*$/.test(line)) {
      flushParagraph()
      closeList()
      flushQuote()
      output.push('<hr>')
      continue
    }

    const quote = line.match(/^\s*>\s?(.*)$/)
    if (quote) {
      flushParagraph()
      closeList()
      quoteLines.push(quote[1])
      continue
    }
    flushQuote()

    const unordered = line.match(/^\s*[-*+]\s+(.+)$/)
    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/)
    if (unordered || ordered) {
      flushParagraph()
      const nextType = unordered ? 'ul' : 'ol'
      if (listType && listType !== nextType) closeList()
      if (!listType) {
        listType = nextType
        output.push(`<${listType}>`)
      }
      output.push(`<li>${renderInline((unordered || ordered)[1])}</li>`)
      continue
    }

    closeList()
    paragraph.push(line)
  }

  if (codeLines !== null) {
    output.push(`<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`)
  }
  flushParagraph()
  closeList()
  flushQuote()
  return output.join('\n')
}
