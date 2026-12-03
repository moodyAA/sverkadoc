import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const pdPdf = path.resolve(process.cwd(), "../tests/fixtures/pd-check.pdf");
const rdPdf = path.resolve(process.cwd(), "../tests/fixtures/rd-check.pdf");

test("inspector can manage a project, review uploads and switch comparison runs", async ({ page }) => {
  let projectName = `E2E-${Date.now()}`;
  let projectId: string | undefined;
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/");
  try {
    await page.getByLabel("Новый проект").fill(projectName);
    const creation = page.waitForResponse((response) =>
      response.request().method() === "POST" && response.url().endsWith("/api/v1/projects")
    );
    await page.getByRole("button", { name: "Создать проект" }).click();
    projectId = (await (await creation).json()).id as string;
    await expect(page.getByRole("heading", { name: projectName })).toBeVisible();

    const projectMenuTrigger = page.getByRole("button", { name: `Действия проекта «${projectName}»` });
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

    const fileInput = page.locator("#pdf-files");
    const pdBuffer = fs.readFileSync(pdPdf);
    await fileInput.setInputFiles([
      { name: "pd-main.pdf", mimeType: "application/pdf", buffer: pdBuffer },
      { name: "pd-remove.pdf", mimeType: "application/pdf", buffer: pdBuffer },
    ]);
    await expect(page.getByText("pd-main.pdf", { exact: false })).toBeVisible();
    await expect(page.getByText("pd-remove.pdf", { exact: false })).toBeVisible();
    await page.getByRole("button", { name: "Удалить файл pd-remove.pdf" }).click();
    await expect(page.getByText("pd-remove.pdf", { exact: false })).toHaveCount(0);
    await expect(page.getByText("pd-main.pdf", { exact: false })).toBeVisible();
    await page.getByRole("button", { name: "Загрузить 1 файл и обработать" }).click();
    await expect(page.locator(".job.job-succeeded")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("Позиции и извлечение")).toBeVisible();
    await expect(page.locator(".position-review-list .position-review-row").first()).toBeVisible();

    await page.getByText("РД / КЖ", { exact: true }).click();
    await fileInput.setInputFiles(rdPdf);
    await page.getByRole("button", { name: "Загрузить 1 файл и обработать" }).click();
    await expect(page.locator(".job.job-succeeded")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByLabel("Комплект для проверки")).toBeVisible();

    await expect(page.getByLabel("Комплект для проверки")).toBeVisible();
    await expect(page.getByLabel("Комплект для проверки").locator("option")).toHaveCount(2);
    await page.reload();
    await page.locator(".project").filter({ hasText: projectName }).click();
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
    await page.locator(".project").filter({ hasText: projectName }).click();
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
    await page.getByRole("button", { name: "Сверить комплекты" }).click();
    const firstJob = await (await firstCompareResponse).json();
    await expect(page.getByText("Сверка завершена")).toBeVisible({ timeout: 30_000 });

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
    const pdfPreview = page.getByRole("region", { name: "PDF-просмотр" });
    const pdfCanvas = pdfPreview.locator("canvas");
    const pdSourcePdf = page.waitForResponse((response) =>
      response.url().includes("/api/v1/sheets/") && response.url().endsWith("/file")
    );
    await ambiguousCard.getByRole("button", { name: "Открыть выбранную позицию ПД" }).click();
    await expect(pdfPreview.getByText("Выбранная позиция-кандидат из ПД")).toBeVisible();
    await expect(pdfPreview.locator(".sheet-label")).toContainText("pd-main.pdf");
    expect((await pdSourcePdf).status()).toBe(200);
    await expect(pdfCanvas).toHaveAttribute("width", /^[1-9]\d*$/);
    await expect(pdfPreview.getByText("Загрузка PDF…")).toHaveCount(0);
    await expect(pdfPreview.getByText("PDF недоступен")).toHaveCount(0);
    await expect(pdfPreview.locator(".bbox")).toHaveCount(0);
    const rdSourcePdf = page.waitForResponse((response) =>
      response.url().includes("/api/v1/sheets/") && response.url().endsWith("/file")
    );
    await ambiguousCard.getByRole("button", { name: "Открыть выбранную позицию РД" }).click();
    await expect(pdfPreview.getByText("Выбранная позиция-кандидат из РД")).toBeVisible();
    await expect(pdfPreview.locator(".sheet-label")).toContainText(path.basename(rdPdf));
    expect((await rdSourcePdf).status()).toBe(200);
    await expect(pdfCanvas).toHaveAttribute("width", /^[1-9]\d*$/);
    await expect(pdfPreview.getByText("Загрузка PDF…")).toHaveCount(0);
    await expect(pdfPreview.getByText("PDF недоступен")).toHaveCount(0);
    await expect(pdfPreview.locator(".bbox")).toHaveCount(0);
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
    await ambiguousCard.getByRole("button", { name: "Сравнить выбранную пару" }).click();
    await expect(ambiguousCard.getByRole("status").filter({ hasText: "Пара выбрана" })).toBeVisible();
    await ambiguousCard.getByRole("button", { name: "Следующая пара" }).click();
    await ambiguousCard.getByRole("button", { name: "Выбрать следующую пару" }).click();
    await expect(leftSelector.locator("option")).toHaveCount(1);
    await expect(rightSelector.locator("option")).toHaveCount(1);
    await ambiguousCard.getByRole("button", { name: "Сравнить выбранную пару" }).click();
    await expect(ambiguousCard.getByRole("status").filter({ hasText: "Пара выбрана" })).toBeVisible();
    await ambiguousCard.getByRole("button", { name: "Готово" }).click();

    const secondCompareResponse = page.waitForResponse((response) =>
      response.request().method() === "POST" && /\/comparisons$/.test(response.url())
    );
    await page.getByRole("button", { name: "Сверить комплекты" }).click();
    await secondCompareResponse;
    await expect.poll(async () => {
      const response = await page.request.get(`/api/v1/projects/${projectId}/comparison-runs`);
      return (await response.json()).length;
    }, { timeout: 30_000 }).toBeGreaterThanOrEqual(2);

    const runsResponse = await page.request.get(`/api/v1/projects/${projectId}/comparison-runs`);
    const runs = await runsResponse.json() as Array<{ id: string }>;
    const history = page.getByLabel("Выбранный запуск сверки");
    await expect(history).toBeVisible();
    await expect(history.locator("option")).toHaveCount(2);
    await expect(page.getByText("Список переключает просмотр уже выполненных сверок.")).toBeVisible();

    const initiallySelectedRun = await history.inputValue();
    const alternateRun = runs.find((run) => run.id !== initiallySelectedRun);
    expect(alternateRun).toBeTruthy();
    const switchedRequest = page.waitForRequest((request) => {
      if (!request.url().includes("/discrepancies")) return false;
      return new URL(request.url()).searchParams.get("run_id") === alternateRun!.id;
    });
    await history.selectOption(alternateRun!.id);
    await switchedRequest;
    await expect(history).toHaveValue(alternateRun!.id);
    await history.selectOption(initiallySelectedRun);
    await expect(history).toHaveValue(initiallySelectedRun);

    const cardBounds = await ambiguousCard.boundingBox();
    expect(cardBounds?.width).toBeGreaterThan(900);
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

    await page.getByRole("button", { name: `Действия проекта «${projectName}»` }).click();
    await page.getByRole("menuitem", { name: "Архивировать проект" }).click();
    await page.locator(".project-filter select").selectOption("archived");
    await expect(page.getByRole("button", { name: `Действия проекта «${projectName}»` })).toBeVisible();
    await page.getByRole("button", { name: `Действия проекта «${projectName}»` }).click();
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
