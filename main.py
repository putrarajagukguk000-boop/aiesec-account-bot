function onOpen() {
  SpreadsheetApp.getUi()
    .createMenu("AIESEC Batch Tools")
    .addItem("Cek Baris TRUE Tanpa Email (Kolom O)", "auditMissingEmails")
    .addItem("Reset Status Baris Terpilih (Kolom J & O)", "resetSelectedRows")
    .addToUi();
}

function auditMissingEmails() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName("Central Data");
  if (!sheet) return;

  const lastRow = sheet.getLastRow();
  if (lastRow < 4) return;

  const data = sheet.getRange(4, 1, lastRow - 3, 15).getValues();
  const missingRows = [];

  for (let i = 0; i < data.length; i++) {
    const rowNum = i + 4;
    const firstName = String(data[i][2] || "").trim();
    const statusJ = String(data[i][9] || "").trim().toUpperCase();
    const emailO = String(data[i][14] || "").trim();

    if (firstName && statusJ === "TRUE" && !emailO) {
      missingRows.push(rowNum);
    }
  }

  const ui = SpreadsheetApp.getUi();
  if (missingRows.length === 0) {
    ui.alert("Semua baris berstatus TRUE sudah memiliki email di kolom O.");
  } else {
    ui.alert("Baris TRUE yang belum punya email di kolom O: " + missingRows.join(", "));
  }
}

function resetSelectedRows() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName("Central Data");
  if (!sheet) return;

  const range = sheet.getActiveRange();
  if (!range) return;

  const startRow = Math.max(4, range.getRow());
  const numRows = range.getNumRows();

  for (let r = startRow; r < startRow + numRows; r++) {
    sheet.getRange("J" + r).setValue("");
    sheet.getRange("O" + r).setValue("");
  }

  SpreadsheetApp.getUi().alert("Status kolom J dan O untuk baris " + startRow + " s.d. " + (startRow + numRows - 1) + " telah di-reset.");
}
