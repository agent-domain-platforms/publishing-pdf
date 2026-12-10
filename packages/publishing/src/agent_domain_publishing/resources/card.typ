// Original synthetic fixed-card template. CC0-1.0.
// The source deliberately has NO assert/preflight gate: raw compile is the baseline.
#set page(width: 210mm, height: 297mm, margin: 0pt)
#set text(font: "Noto Sans KR", size: 9pt, lang: "ko")
#set par(leading: 3pt)
#let doc = json(sys.inputs.at("data"))
#let asset-root = sys.inputs.at("assets")
// The renderer supplies slots only after validating their IDs, SKU bijection,
// and fixed contract coordinates. Plain v1 input retains its default placement.
#let placements = doc.at("slots", default: (
  (id: "card-A", sku: "SKU-A", x_mm: 15, y_mm: 40),
  (id: "card-B", sku: "SKU-B", x_mm: 110, y_mm: 40),
))

// Values are literal text, never evaluated as Typst markup. Explicit linebreaks
// preserve LF rather than treating a newline embedded in a string as whitespace.
#let literal-lines(value) = value.split("\n").map(line => text(line)).join(linebreak())
#let field-body(value, size, weight, fill) = text(
  size: size, weight: weight, fill: fill, hyphenate: false,
  top-edge: "ascender", bottom-edge: "descender", literal-lines(value),
)
#let field-at(slot-id, sku, field, value, x, y, height, size, weight: "regular", fill: black) = {
  place(top + left, dx: x, dy: y, context {
    let body = field-body(value, size, weight, fill)
    let extent = measure(body, width: 70mm)
    // measure(width: ...) can report the constraint even when a long ASCII run
    // paints beyond it. Probe those unbreakable runs at natural width as well.
    // This is a supplement, not a universal Unicode line-break/PDF ink oracle.
    let run-widths = value.matches(regex("[A-Za-z0-9]+")).map(match => measure(field-body(match.text, size, weight, fill)).width)
    let run-width = run-widths.fold(0pt, (largest, next) => calc.max(largest, next))
    metadata((slot_id: slot-id, sku: sku, field: field,
      width_pt: extent.width / 1pt, height_pt: extent.height / 1pt,
      max_unbreakable_width_pt: run-width / 1pt,
      allowed_width_pt: 70mm / 1pt, allowed_height_pt: height / 1pt,
      origin_x_pt: x / 1pt, origin_y_pt: y / 1pt))
    // Width is fixed; no clipping, scaling, truncation, or automatic font change.
    // Height remains natural so overflowing content stays visible for the oracle.
    block(width: 70mm, breakable: false, body)
  })
}

#place(top + left, dx: 15mm, dy: 12mm)[
  #text(size: 18pt, weight: "bold", fill: rgb("#182D45"))[SYNTHETIC CATALOG]
]
#place(top + left, dx: 15mm, dy: 24mm)[합성 상품 카드 / 기술 검증 전용 / NOT FOR PRODUCTION]

#for pos in placements {
  let p = doc.products.find(product => product.sku == pos.sku)
  let x = pos.x_mm * 1mm
  let y = pos.y_mm * 1mm
  place(top + left, dx: x, dy: y, rect(width: 80mm, height: 110mm, radius: 2mm, fill: rgb("#FAFBFD"), stroke: 0.5pt + rgb("#CCD5DF")))
  field-at(pos.id, p.sku, "name", p.at("name", default: ""), x + 5mm, y + 5mm, 8mm, 13pt, weight: "bold")
  field-at(pos.id, p.sku, "sku", p.sku, x + 5mm, y + 13mm, 8mm, 8pt, fill: rgb("#54687C"))
  place(top + left, dx: x + 5mm, dy: y + 21mm, image(asset-root + "/" + p.image, width: 70mm, height: 30mm, fit: "contain"))
  // Dashed box makes overflow visible; it does not clip or hide text.
  place(top + left, dx: x + 5mm, dy: y + 55mm, rect(width: 70mm, height: 23mm, stroke: (paint: rgb("#B8C6D5"), thickness: 0.4pt, dash: "dashed")))
  field-at(pos.id, p.sku, "description", p.at("description", default: ""), x + 5mm, y + 55mm, 23mm, 9pt)
  field-at(pos.id, p.sku, "price", "KRW " + p.at("price", default: ""), x + 5mm, y + 86mm, 9mm, 14pt, weight: "bold", fill: rgb("#182D45"))
  field-at(pos.id, p.sku, "spec", "SPEC " + p.at("spec", default: ""), x + 5mm, y + 97mm, 9mm, 10pt)
}
#place(top + left, dx: 15mm, dy: 278mm)[원본 합성 도형과 문구만 사용. 실제 고객·상품 자료가 아닙니다.]
