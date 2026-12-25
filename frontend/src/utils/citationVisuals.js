// Keep in sync with the server's selected_visual_indices.
export function selectCitationVisuals(citations) {
  const selected = []
  const seen = new Set()
  if (!Array.isArray(citations)) return selected
  for (const [citationIndex, citation] of citations.entries()) {
    if (citation?.chunk_type !== 'visual_asset' ||
        typeof citation.image_path !== 'string' || !citation.image_path.trim() ||
        typeof citation.chunk_id !== 'string' || !citation.chunk_id.trim() ||
        seen.has(citation.image_path)) continue
    seen.add(citation.image_path)
    selected.push({ citationIndex, citation })
    if (selected.length === 3) break
  }
  return selected
}
