// Original fixed-slot catalogue table, Apache-2.0.
// Raw compilation never substitutes for the Python PDF inspection gate.
#set page(width: 210mm, height: 297mm, margin: 0pt)
#set text(font: "Noto Sans KR", size: 9pt, lang: "ko", hyphenate: false,
  top-edge: "ascender", bottom-edge: "descender")
#set par(leading: 3pt)
#let doc = json(sys.inputs.at("data"))
#let fields = ("id", "name", "price", "spec")
#let headers = ("ID", "Name", "Price", "Spec")
#let edges = (15mm, 43mm, 109mm, 139mm, 195mm)
#let per-page = 11
#let page-count = calc.ceil(doc.rows.len() / per-page)
#let literal(value) = value.split("\n").map(line => text(line)).join(linebreak())
#let body(value) = text(size: 9pt, weight: "regular", literal(value))
#let cell(row, field, x, y, width) = {
  place(top + left, dx: x + 2mm, dy: y + 3mm, context {
    let content = body(row.at(field))
    let extent = measure(content, width: width - 4mm)
    let runs = row.at(field).matches(regex("[A-Za-z0-9]+")).map(item => measure(body(item.text)).width)
    metadata((row_id: row.id, field: field, page: here().page(),
      width_pt: extent.width / 1pt, height_pt: extent.height / 1pt,
      max_unbreakable_width_pt: runs.fold(0pt, (a, b) => calc.max(a, b)) / 1pt,
      origin_x_pt: (x + 2mm) / 1pt, origin_y_pt: (y + 3mm) / 1pt,
      allowed_width_pt: (width - 4mm) / 1pt, allowed_height_pt: 15mm / 1pt))
    // Height is natural: excess text remains visible, never clipped or shrunk.
    block(width: width - 4mm, breakable: false, content)
  })
}
#for page-index in range(page-count) {
  if page-index > 0 { pagebreak() }
  place(top + left, dx: 15mm, dy: 13mm,
    text(size: 16pt, weight: "bold", fill: rgb("#182D45"), "CATALOG TABLE"))
  for column in range(4) {
    let x = edges.at(column)
    let width = edges.at(column + 1) - x
    place(top + left, dx: x, dy: 28mm,
      rect(width: width, height: 10mm, fill: rgb("#E8EEF5"), stroke: .4pt + rgb("#AAB8C8")))
    place(top + left, dx: x + 2mm, dy: 31mm,
      text(size: 9pt, weight: "bold", headers.at(column)))
  }
  let start = page-index * per-page
  let stop = calc.min(start + per-page, doc.rows.len())
  for index in range(start, stop) {
    let row = doc.rows.at(index)
    let y = 38mm + (index - start) * 20mm
    for column in range(4) {
      let x = edges.at(column)
      let width = edges.at(column + 1) - x
      place(top + left, dx: x, dy: y,
        rect(width: width, height: 20mm, fill: if calc.even(index - start) { white } else { rgb("#F6F8FB") },
          stroke: .4pt + rgb("#C4CEDA")))
      cell(row, fields.at(column), x, y, width)
    }
  }
  place(top + left, dx: 15mm, dy: 279mm,
    text(size: 8pt, fill: rgb("#54687C"), "Page " + str(page-index + 1) + " / " + str(page-count)))
}
