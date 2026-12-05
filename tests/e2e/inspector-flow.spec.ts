import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const pdPdf = path.resolve(process.cwd(), "../tests/fixtures/pd-check.pdf");
const rdPdf = path.resolve(process.cwd(), "../tests/fixtures/rd-check.pdf");

test.use({ actionTimeout: 10_000 });

test("inspector can manage a project, review uploads and switch comparison runs", async ({ page }) => {
  test.setTimeout(120_000);
  let projectName = `E2E-${Date.now()}`;
  let projectId: string | undefined;
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");
  const sidebar = page.getByRole("complementary", { name: "Проекты" });
  const revealSidebar = async () => {
    await page.mouse.move(900, 200);
    await page.mouse.move(10, 200);
  };
  try {
    await revealSidebar();
    await sidebar.getByLabel("Новый проект").fill(projectName);
    const creation = page.waitForResponse((response) =>
      response.request().method() === "POST" && response.url().endsWith("/api/v1/projects")
    );
    await sidebar.getByRole("button", { name: "Создать проект", exact: true }).click();
    projectId = (await (await creation).json()).id as string;
    await expect(page.getByRole("heading", { name: projectName })).toBeVisible();
    await expect.poll(async () => (await sidebar.boundingBox())?.x ?? 0).toBeLessThan(0);

    await revealSidebar();
    const projectMenuTrigger = sidebar.getByRole("button", { name: `Действия проекта «${projectName}»` });
    await projectMenuTrigger.click();
    await expect(page.getByRole("menuitem", { name: "Переименовать проект" })).toBeFocused();
    await expect(page.getByRole("menuitem", { name: "Архивировать проект" })).toBeVisible();
    await expect(page.getByRole("menuitem", { name: "Удалить проект" })).toBeVisible();
    await page.keyboard.press("ArrowDown");
    await expect(page.getByRole("menuitem", { name: "Архивировать проект" })).toBeFocused();
    await page.keyboard.press("ArrowUp");
    await expect(page.getByRole("menuitem", { name: "Переименовать проект" })).toBeFocused();
    const renamedProjectName = `${projectName}-Переименован`;
    await page.getByRole("menuitem", { name: "Переименовать проект" }).click();
    await page.getByLabel("Новое название проекта").fill(renamedProjectName);
    await page.getByRole("button", { name: "Сохранить", exact: true }).click();
    await expect(page.getByRole("heading", { name: renamedProjectName })).toBeVisible();
    projectName = renamedProjectName;
    await page.keyboard.press("Escape");
    await expect(page.getByRole("menuitem", { name: "Архивировать проект" })).toHaveCount(0);

    const pdFileInput = page.locator("#pd-files");
    const rdFileInput = page.locator("#rd-files");
    const pdBuffer = fs.readFileSync(pdPdf);
    await pdFileInput.setInputFiles([
      { name: "pd-main.pdf", mimeType: "application/pdf", buffer: pdBuffer },
      { name: "pd-remove.pdf", mimeType: "application/pdf", buffer: pdBuffer },
    ]);
    await expect(page.getByText("pd-main.pdf", { exact: false })).toBeVisible();
    await expect(page.getByText("pd-remove.pdf", { exact: false })).toBeVisible();
    await page.getByRole("button", { name: "Удалить файл pd-remove.pdf" }).click();
    await expect(page.getByText("pd-remove.pdf", { exact: false })).toHaveCount(0);
    await expect(page.getByText("pd-main.pdf", { exact: false })).toBeVisible();
    await rdFileInput.setInputFiles({ name: path.basename(rdPdf), mimeType: "application/pdf", buffer: fs.readFileSync(rdPdf) });
    await expect(page.getByText(path.basename(rdPdf), { exact: false })).toBeVisible();
    await page.getByRole("button", { name: "Загрузить и обработать · 2 файла" }).click();
    await expect(page.locator(".job.job-succeeded")).toHaveCount(2, { timeout: 30_000 });
    await expect(page.getByText("Позиции и извлечение")).toBeVisible();
    await expect(page.locator(".position-review-list .position-review-row").first()).toBeVisible();
    await expect(page.getByText(/Уверенность\s+\d+\s*%/)).toHaveCount(0);
    await expect(page.getByLabel("Комплект для проверки")).toBeVisible();
    const registryType = page.getByLabel("Тип документации");
    const registryFile = page.getByLabel("Файл документации");
    await expect(registryType).toBeVisible();
    await expect(registryFile).toBeVisible();
    expect(await registryType.evaluate((element) => getComputedStyle(element).color)).toBe("rgb(255, 255, 255)");
    expect(await registryFile.evaluate((element) => getComputedStyle(element).color)).toBe("rgb(255, 255, 255)");

    await expect(page.getByLabel("Комплект для проверки")).toBeVisible();
    await expect(page.getByLabel("Комплект для проверки").locator("option")).toHaveCount(2);
    await page.reload();
    await expect(page.getByRole("heading", { name: projectName })).toBeVisible();
    await expect(page.getByText("Позиции и извлечение")).toBeVisible();
    await expect(page.getByLabel("Комплект для проверки").locator("option")).toHaveCount(2);
    const reviewSetPicker = page.getByLabel("Комплект для проверки");
    const rdSetId = await reviewSetPicker.locator("option").filter({ hasText: "РД / КЖ" }).getAttribute("value");
    expect(rdSetId).toBeTruthy();
    await reviewSetPicker.selectOption(rdSetId!);
    const pdPositionsResponse = await page.request.get(`/api/v1/projects/${projectId}/positions?document_set_id=${rdSetId}`);
    const storedPositions = await pdPositionsResponse.json() as Array<{ id: string; name: string }>;
    const targetPosition = storedPositions[0];
    const reviewRows = page.locator(".position-review-list .position-review-row");
    const reviewRow = reviewRows.filter({ hasText: targetPosition.name }).first();
    await expect(reviewRow).toBeVisible();
    await reviewRow.getByRole("button", { name: "Исправить поля" }).click();
    const positionName = reviewRow.getByLabel("Наименование");
    const originalPositionName = await positionName.inputValue();
    const editedPositionName = `${originalPositionName} · проверка`;
    await positionName.fill(editedPositionName);
    const editResponse = page.waitForResponse((response) =>
      response.request().method() === "PATCH" && response.url().endsWith(`/positions/${targetPosition.id}`)
    );
    await reviewRow.getByRole("button", { name: "Сохранить исправление" }).click();
    expect((await editResponse).ok()).toBeTruthy();
    await expect(reviewRows.filter({ hasText: editedPositionName })).toBeVisible();

    await page.reload();
    await expect(page.getByRole("heading", { name: projectName })).toBeVisible();
    await expect(page.getByText("Позиции и извлечение")).toBeVisible();
    await page.getByLabel("Комплект для проверки").selectOption(rdSetId!);
    const restoredReviewRow = page.locator(".position-review-list .position-review-row").filter({ hasText: editedPositionName }).first();
    await expect(restoredReviewRow).toContainText(editedPositionName);
    await restoredReviewRow.getByRole("button", { name: "Исправить поля" }).click();
    await restoredReviewRow.getByLabel("Наименование").fill(originalPositionName);
    const restoreResponse = page.waitForResponse((response) =>
      response.request().method() === "PATCH" && response.url().endsWith(`/positions/${targetPosition.id}`)
    );
    await restoredReviewRow.getByRole("button", { name: "Сохранить исправление" }).click();
    expect((await restoreResponse).ok()).toBeTruthy();
    await expect(page.locator(".position-review-list .position-review-row").filter({ hasText: originalPositionName })).toBeVisible();

    const firstCompareResponse = page.waitForResponse((response) =>
      response.request().method() === "POST" && /\/comparisons$/.test(response.url())
    );
    await page.getByRole("button", { name: "Сверить выбранные комплекты" }).click();
    const firstJob = await (await firstCompareResponse).json();
    await expect(page.getByText("Сверка завершена")).toBeVisible({ timeout: 30_000 });

    const pdfPreview = page.getByRole("region", { name: "PDF-просмотр" });
    const pdfCanvas = pdfPreview.locator("canvas");
    const sheetListResponse = await page.request.get(`/api/v1/projects/${projectId}/sheets`);
    expect(sheetListResponse.ok()).toBeTruthy();
    const sheets = await sheetListResponse.json() as Array<{ id: string; file_name: string; page_number: number }>;
    const mismatchCard = page.locator(".discrepancy-list > li").filter({ hasText: "Параметр отличается" });
    const sourceSwitch = pdfPreview.getByRole("group", { name: "Источник расхождения" });
    const returnToDiscrepancy = pdfPreview.getByRole("button", { name: "К расхождению", exact: true });
    for (const [side, fileName] of [["ПД", "pd-main.pdf"], ["РД", path.basename(rdPdf)]] as const) {
      const sheet = sheets.find((entry) => entry.file_name === fileName && entry.page_number === 1);
      expect(sheet, `исходный лист ${side}`).toBeDefined();
      const openSource = mismatchCard.getByRole("button", { name: new RegExp(`^Открыть лист ${side}`) });
      const pdfRequest = page.waitForResponse((response) =>
        new URL(response.url()).pathname === `/api/v1/sheets/${sheet!.id}/file`
      );
      await openSource.click();
      expect((await pdfRequest).ok()).toBeTruthy();
      await expect(pdfPreview.locator(".sheet-label")).toContainText(fileName);
      await expect(pdfPreview.locator(".sheet-label")).toContainText(/\b1\b/);
      await expect(sourceSwitch.getByRole("button", { name: side, exact: true })).toHaveAttribute("aria-pressed", "true");
      await expect(pdfCanvas).toBeVisible();
      await expect(pdfPreview.getByText("PDF недоступен")).toHaveCount(0);
      await expect(pdfPreview.locator(".bbox")).toHaveCount(0);
      await expect(returnToDiscrepancy).toBeHidden();
    }

    const showBoth = pdfPreview.getByRole("button", { name: "Показать ПД и РД рядом" });
    const showOne = pdfPreview.getByRole("button", { name: "Открыть один лист" });
    const pdPanel = pdfPreview.getByRole("region", { name: "Лист ПД" });
    const rdPanel = pdfPreview.getByRole("region", { name: "Лист РД" });
    await showBoth.click();
    await expect(pdPanel.locator(".sheet-label")).toContainText("pd-main.pdf");
    await expect(rdPanel.locator(".sheet-label")).toContainText(path.basename(rdPdf));
    await expect(pdPanel.locator("canvas")).toBeVisible();
    await expect(rdPanel.locator("canvas")).toBeVisible();
    await expect(pdfPreview.locator(".bbox")).toHaveCount(0);
    const pdBounds = await pdPanel.boundingBox();
    const rdBounds = await rdPanel.boundingBox();
    expect(pdBounds).not.toBeNull();
    expect(rdBounds).not.toBeNull();
    expect(pdBounds!.x + pdBounds!.width).toBeLessThanOrEqual(rdBounds!.x);
    expect(pdBounds!.y).toBeCloseTo(rdBounds!.y, 0);

    const zoomIn = pdfPreview.getByRole("button", { name: "Увеличить масштаб" });
    const sourcePanes = pdfPreview.locator(".pdf-source-pane .paper");
    await zoomIn.click();
    await expect.poll(() => sourcePanes.evaluateAll((panes) =>
      panes.map((pane) => pane.scrollWidth > pane.clientWidth)
    )).toEqual([true, true]);
    const offsets = await sourcePanes.evaluateAll((panes) => panes.map((pane) => {
      pane.scrollLeft = Math.min(40, (pane.scrollWidth - pane.clientWidth) / 2);
      return pane.scrollLeft;
    }));
    expect(offsets.every((offset) => offset > 0)).toBe(true);
    await zoomIn.click();
    await expect.poll(() => sourcePanes.evaluateAll((panes) =>
      panes.map((pane) => pane.scrollLeft)
    )).toEqual(offsets);
    await pdfPreview.getByRole("button", { name: "Сбросить", exact: true }).click();

    await showOne.click();
    await expect(pdPanel).toBeHidden();
    await expect(rdPanel).toBeHidden();
    await expect(pdfCanvas).toHaveCount(1);
    await expect(pdfPreview.locator(".sheet-label")).toContainText(path.basename(rdPdf));

    await showBoth.click();
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(showBoth).toBeHidden();
    await expect(pdPanel).toBeHidden();
    await expect(rdPanel).toBeHidden();
    await sourceSwitch.getByRole("button", { name: "ПД", exact: true }).click();
    await expect(sourceSwitch.getByRole("button", { name: "ПД", exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(pdfPreview.locator(".sheet-label")).toContainText("pd-main.pdf");
    await sourceSwitch.getByRole("button", { name: "РД", exact: true }).click();
    await expect(sourceSwitch.getByRole("button", { name: "РД", exact: true })).toHaveAttribute("aria-pressed", "true");
    await expect(pdfPreview.locator(".sheet-label")).toContainText(path.basename(rdPdf));
    await expect(pdfCanvas).toBeVisible();
    const openMobileRd = mismatchCard.getByRole("button", { name: /^Открыть лист РД/ });
    await openMobileRd.click();
    await expect(pdfPreview).toBeFocused();
    await returnToDiscrepancy.click();
    await expect(openMobileRd).toBeFocused();
    await page.setViewportSize({ width: 1440, height: 1000 });

    const missingCard = page.locator(".discrepancy-list > li").filter({ hasText: "Позиция ПД отсутствует в РД" });
    const openMissingPd = missingCard.getByRole("button", { name: /^Открыть лист ПД/ });
    await expect(openMissingPd).toBeVisible();
    await expect(missingCard.getByRole("button", { name: /^Открыть лист РД/ })).toHaveCount(0);
    await expect(missingCard.getByText("Нет позиции", { exact: true })).toBeVisible();
    await openMissingPd.click();
    await expect(showBoth).toBeHidden();
    await expect(pdfPreview.locator(".sheet-label")).toContainText("pd-main.pdf");
    await expect(pdfCanvas).toBeVisible();

    const ambiguousCard = page.locator(".discrepancy-list li").filter({ hasText: "Повтор марки" }).first();
    await expect(ambiguousCard).toBeVisible();
    await ambiguousCard.getByRole("button", { name: "Выбрать соответствующие позиции" }).click();
    await expect(ambiguousCard.getByLabel("Позиция в ПД")).toBeVisible();
    const leftSelector = ambiguousCard.getByLabel("Позиция в ПД");
    const rightSelector = ambiguousCard.getByLabel("Позиция в РД");
    const leftCandidates = await leftSelector.locator("option").evaluateAll((options) => options.map((option) => (option as HTMLOptionElement).value));
    const rightCandidates = await rightSelector.locator("option").evaluateAll((options) => options.map((option) => (option as HTMLOptionElement).value));
    expect(leftCandidates).toHaveLength(2);
    expect(rightCandidates).toHaveLength(2);
    const firstManualPair = { left: leftCandidates[0], right: rightCandidates[0] };
    await leftSelector.selectOption(firstManualPair.left);
    await rightSelector.selectOption(firstManualPair.right);
    await expect(ambiguousCard.getByRole("button", { name: /^Открыть выбранную позицию (ПД|РД)$/ })).toHaveCount(0);
    await ambiguousCard.getByRole("button", { name: "Сравнить выбранную пару" }).click();
    await expect(ambiguousCard.getByRole("status").filter({ hasText: "Пара выбрана" })).toBeVisible();
    await ambiguousCard.getByRole("button", { name: "Следующая пара" }).click();
    await ambiguousCard.getByRole("button", { name: "Выбрать следующую пару" }).click();
    await expect(leftSelector.locator("option")).toHaveCount(1);
    await expect(rightSelector.locator("option")).toHaveCount(1);
    const secondManualPair = { left: await leftSelector.inputValue(), right: await rightSelector.inputValue() };
    await ambiguousCard.getByRole("button", { name: "Сравнить выбранную пару" }).click();
    await expect(ambiguousCard.getByRole("status").filter({ hasText: "Пара выбрана" })).toBeVisible();

    await ambiguousCard.getByRole("button", { name: "Изменить последнюю пару" }).click();
    await expect(leftSelector).toBeVisible();
    await expect(rightSelector).toBeVisible();
    await expect(leftSelector).toHaveValue(secondManualPair.left);
    await expect(rightSelector).toHaveValue(secondManualPair.right);
    await expect(leftSelector.locator("option")).toHaveCount(1);
    await expect(rightSelector.locator("option")).toHaveCount(1);
    await ambiguousCard.getByRole("button", { name: "Изменить последнюю пару" }).click();
    await expect(leftSelector.locator("option")).toHaveCount(2);
    await expect(rightSelector.locator("option")).toHaveCount(2);
    await expect(leftSelector).toHaveValue(firstManualPair.left);
    await expect(rightSelector).toHaveValue(firstManualPair.right);
    const alternativeRight = rightCandidates.find((id) => id !== firstManualPair.right);
    expect(alternativeRight).toBeTruthy();
    await leftSelector.selectOption(firstManualPair.left);
    await rightSelector.selectOption(alternativeRight!);
    const alternativePair = { left: await leftSelector.inputValue(), right: await rightSelector.inputValue() };
    expect(alternativePair.right).not.toBe(firstManualPair.right);
    const alternativeName = storedPositions.find((position) => position.id === alternativePair.right)?.name;
    expect(alternativeName).toBeTruthy();
    await expect(ambiguousCard.getByRole("button", { name: /^Открыть лист РД/ })).toContainText(alternativeName!);
    await ambiguousCard.getByRole("button", { name: "Сравнить выбранную пару" }).click();
    await expect(ambiguousCard.getByRole("status").filter({ hasText: "Пара выбрана" })).toBeVisible();
    await ambiguousCard.getByRole("button", { name: "Следующая пара" }).click();
    await ambiguousCard.getByRole("button", { name: "Выбрать следующую пару" }).click();
    await expect(leftSelector.locator("option")).toHaveCount(1);
    await expect(rightSelector.locator("option")).toHaveCount(1);
    await ambiguousCard.getByRole("button", { name: "Сравнить выбранную пару" }).click();
    await expect(ambiguousCard.getByRole("status").filter({ hasText: "Пара выбрана" })).toBeVisible();
    await ambiguousCard.getByRole("button", { name: "Готово" }).click();

    const history = page.getByLabel("Выбранный запуск сверки");
    const previousRunId = await history.inputValue();
    const secondCompareResponse = page.waitForResponse((response) =>
      response.request().method() === "POST" && /\/comparisons$/.test(response.url())
    );
    await page.getByRole("button", { name: "Запустить новую сверку" }).click();
    await page.getByRole("button", { name: "Создать новый запуск" }).click();
    expect((await secondCompareResponse).ok()).toBeTruthy();
    await expect.poll(async () => {
      const response = await page.request.get(`/api/v1/projects/${projectId}/comparison-runs`);
      return (await response.json()).length;
    }, { timeout: 30_000 }).toBeGreaterThanOrEqual(2);

    const runsResponse = await page.request.get(`/api/v1/projects/${projectId}/comparison-runs`);
    const runs = await runsResponse.json() as Array<{ id: string }>;
    await expect(history).toBeVisible();
    await expect(history.locator("option")).toHaveCount(2);
    const newRun = runs.find((run) => run.id !== previousRunId);
    expect(newRun).toBeTruthy();
    await expect(history).toHaveValue(newRun!.id);
    const ambiguityStatus = ambiguousCard.locator(".review-actions .status");
    await expect(ambiguityStatus).toHaveText("На проверке");
    await history.selectOption(previousRunId);
    await expect(history).toHaveValue(previousRunId);
    await expect(ambiguityStatus).toHaveText("Подтверждено");
    await history.selectOption(newRun!.id);
    await expect(history).toHaveValue(newRun!.id);
    await expect(ambiguityStatus).toHaveText("На проверке");

    const discrepanciesBounds = await page.getByRole("region", { name: "Расхождения" }).boundingBox();
    const previewBounds = await pdfPreview.boundingBox();
    expect(discrepanciesBounds).not.toBeNull();
    expect(previewBounds).not.toBeNull();
    expect(discrepanciesBounds!.x + discrepanciesBounds!.width).toBeLessThanOrEqual(previewBounds!.x);
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.getByRole("button", { name: `Действия проекта «${projectName}»` })).toBeVisible();
    const mobileWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(mobileWidth).toBeLessThanOrEqual(390);
    await page.setViewportSize({ width: 1440, height: 1000 });

    const xlsxDownload = page.waitForEvent("download");
    await page.getByRole("link", { name: "XLSX" }).click();
    expect((await xlsxDownload).suggestedFilename()).toContain("protocol");
    const pdfDownload = page.waitForEvent("download");
    await page.getByRole("link", { name: "PDF", exact: true }).click();
    expect((await pdfDownload).suggestedFilename()).toContain("protocol");

    await revealSidebar();
    const renamedMenuTrigger = sidebar.getByRole("button", { name: `Действия проекта «${projectName}»` });
    await renamedMenuTrigger.click();
    await page.getByRole("menuitem", { name: "Архивировать проект" }).click();
    await expect(renamedMenuTrigger).toHaveCount(0);
    await revealSidebar();
    await sidebar.getByLabel("Показать проекты").click();
    await page.getByRole("option", { name: "Архивные проекты", exact: true }).click();
    await expect(renamedMenuTrigger).toBeVisible();
    await renamedMenuTrigger.click();
    await page.getByRole("menuitem", { name: "Удалить проект" }).click();
    await expect(page.getByRole("group", { name: `Подтверждение удаления проекта «${projectName}»` })).toBeVisible();
    await page.getByRole("button", { name: "Удалить проект", exact: true }).click();
    await expect(page.getByText(projectName, { exact: true })).toHaveCount(0);
    projectId = undefined;

    expect(firstJob.id).toBeTruthy();
  } finally {
    if (projectId) await page.request.delete(`/api/v1/projects/${projectId}`, { timeout: 5_000 }).catch(() => undefined);
  }
});
