import test from 'node:test'
import assert from 'node:assert/strict'
import { renderMarkdown } from '../src/utils/markdown.js'

test('chapter table and surrounding paragraphs', () => {
  const html = renderMarkdown('当前章节\n\n| 章节 | 标题 |\n|---|---|\n| 第1章 | 软件工程学概述 |\n| 第6章 | 详细设计 |\n\n后续章节未入库。')
  assert.match(html, /<p>当前章节<\/p>/)
  assert.match(html, /<table><thead><tr><th>章节<\/th><th>标题<\/th><\/tr><\/thead>/)
  assert.match(html, /<td>第6章<\/td><td>详细设计<\/td>/)
  assert.match(html, /<\/table>\n<p>后续章节未入库。<\/p>/)
})

test('table formatting, citations, alignment and optional outer pipes', () => {
  const html = renderMarkdown('类型 | 含义\r\n:--- | ---:\r\n数据 | **低耦合**【1】\r\n类型二 | `x|y`')
  assert.match(html, /<th style="text-align:left">类型<\/th>/)
  assert.match(html, /<td style="text-align:right"><strong>低耦合<\/strong>【1】<\/td>/)
  assert.match(html, /<code>x\|y<\/code>/)
})

test('escaped pipes and trailing slash compatibility', () => {
  const html = renderMarkdown('| A | B |\\\n|---|---|\\\n| a\\|b | c |\\')
  assert.match(html, /<td>a\|b<\/td><td>c<\/td>/)
})

test('empty cells and shorter rows retain column shape', () => {
  const html = renderMarkdown('| A | B | C |\n|---|---|---|\n| x || z |\n| y |')
  assert.match(html, /<td>x<\/td><td><\/td><td>z<\/td>/)
  assert.match(html, /<td>y<\/td><td><\/td><td><\/td>/)
})

test('malformed tables and fenced code remain literal', () => {
  assert.doesNotMatch(renderMarkdown('| A | B |\n|---|\n| x | y |'), /<table>/)
  assert.doesNotMatch(renderMarkdown('```\n| A | B |\n|---|---|\n| x | y |\n```'), /<table>/)
  assert.doesNotMatch(renderMarkdown('x | y | z'), /<table>/)
  assert.match(renderMarkdown('| A | B |\n|---|---|\n| x | y | z |'), /<p>\| x \| y \| z \|<\/p>/)
})

test('numeric entities render as text without enabling raw HTML', () => {
  const html = renderMarkdown('标题&#x662F;原图。\n\n| A | B |\n|---|---|\n| &#60;script&#62; | <img src=x onerror=alert(1)> |')
  assert.match(html, /标题是原图/)
  assert.match(html, /&lt;script&gt;/)
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/)
  assert.doesNotMatch(html, /<script|<img/)
  assert.match(renderMarkdown('`&#x662F;`'), /<code>&amp;#x662F;<\/code>/)
})

test('ordinary Markdown does not regress; unsafe links stay plain', () => {
  const html = renderMarkdown('## 标题\n\n- **重点**\n- [安全](https://example.com)\n\n> 引用\n\n[危险](javascript:alert(1))')
  assert.match(html, /<h2>标题<\/h2>/)
  assert.match(html, /<ul>\n<li><strong>重点<\/strong><\/li>/)
  assert.match(html, /<a href="https:\/\/example.com"/)
  assert.match(html, /<blockquote>/)
  assert.doesNotMatch(html, /href="javascript:/)
})
