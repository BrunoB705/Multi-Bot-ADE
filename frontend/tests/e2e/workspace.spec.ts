import { expect, test } from "@playwright/test";

test("flujo completo en navegador: login, proyecto, dos agentes, sala grupal, chat, board y activity", async ({
  page,
}) => {
  await page.goto("/login");

  await page.fill("#email", "owner@local.ade");
  await page.fill("#password", "changeme_owner_password");
  await page.click('button[type="submit"]');

  await page.waitForURL("**/workspace");
  await expect(page.getByText("Multi-Bot ADE")).toBeVisible();

  // 1. Crear proyecto único desde el switcher compacto del sidebar
  const projectName = `E2E-${Date.now()}`;
  await page.click('button[aria-label="Nuevo proyecto"]');
  await page.fill('input[placeholder="Nuevo proyecto..."]', projectName);
  await page.click('button[aria-label="Crear proyecto"]');
  await expect(page.getByText(projectName).first()).toBeVisible();

  // 2. Crear dos agentes usando el modal Nuevo Bot
  await page.click('button[aria-label="Nuevo bot"]');
  await page.fill('input[placeholder="slug (ej: investigador)"]', "investigador");
  await page.fill('input[placeholder="Nombre visible"]', "Investigador");
  await page.locator('[role="dialog"] button[type="submit"]:has-text("Crear")').click();
  await expect(page.getByText("@investigador").first()).toBeVisible();

  await page.click('button[aria-label="Nuevo bot"]');
  await page.fill('input[placeholder="slug (ej: investigador)"]', "operador");
  await page.fill('input[placeholder="Nombre visible"]', "Operador");
  await page.locator('[role="dialog"] button[type="submit"]:has-text("Crear")').click();
  await expect(page.getByText("@operador").first()).toBeVisible();

  // 3. Crear sala grupal con ambos agentes desde el modal Nueva conversación
  await page.click('button[aria-label="Nueva conversación"]');
  await page.fill('input[placeholder="Nombre de la sala grupal..."]', "Sala E2E");
  const checkboxes = page.locator('[role="dialog"] form input[type="checkbox"]');
  const count = await checkboxes.count();
  for (let i = 0; i < count; i++) {
    const labelText = await checkboxes.nth(i).locator("..").innerText();
    if (labelText.includes("@investigador") || labelText.includes("@operador")) {
      await checkboxes.nth(i).check();
    }
  }
  await page.click('button:has-text("Crear sala grupal")');
  await expect(page.getByText("Sala E2E").first()).toBeVisible();

  // 4. Enviar mensaje mencionando a @investigador y verificar respuesta real del worker vía SSE
  await page.fill(
    'input[aria-label="Mensaje para el agente"]',
    "@investigador hola desde Playwright"
  );
  await page.click('button[aria-label="Enviar"]');
  await expect(page.getByText("[Mock mock-default] Recibido: @investigador hola desde Playwright")).toBeVisible({
    timeout: 15_000,
  });

  // 5. Abrir panel derecho (si está oculto), publicar nota en Board y verificar Activity
  const rightPanel = page.locator('aside[aria-label="Panel operativo derecho"]');
  const boardTab = rightPanel.locator('button[role="tab"]:has-text("Board")');
  if (!(await boardTab.isVisible())) {
    await page.click('button[aria-label="Alternar panel derecho"]');
  }
  await boardTab.click();
  await page.fill(
    'input[placeholder*="Título de la nota"]',
    "Hallazgo Playwright"
  );
  await page.fill('textarea[placeholder*="Hallazgo"]', "Verificado en navegador real.");
  await page.click('button:has-text("Publicar nota")');
  await expect(page.getByText("Hallazgo Playwright")).toBeVisible();

  await rightPanel.locator('button[role="tab"]:has-text("Activity")').click();
  await expect(page.getByText("Total Corridas")).toBeVisible();
  await expect(page.getByText("Traza de Ejecuciones y Tool Calls")).toBeVisible();
});
