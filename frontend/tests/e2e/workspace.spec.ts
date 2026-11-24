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

  // 1. Crear proyecto único
  const projectName = `E2E-${Date.now()}`;
  await page.fill('input[placeholder="Nuevo proyecto..."]', projectName);
  await page.click('button[aria-label="Crear proyecto"]');
  await expect(page.getByText(`Proyecto: ${projectName}`)).toBeVisible();

  // 2. Crear dos agentes
  await page.fill('input[placeholder="slug (ej: investigador)"]', "investigador");
  await page.fill('input[placeholder="Nombre visible"]', "Investigador");
  await page.click('button:has-text("Crear")');
  await expect(page.getByText("@investigador", { exact: true }).first()).toBeVisible();

  await page.fill('input[placeholder="slug (ej: investigador)"]', "operador");
  await page.fill('input[placeholder="Nombre visible"]', "Operador");
  await page.click('button:has-text("Crear")');
  await expect(page.getByText("@operador", { exact: true }).first()).toBeVisible();

  // 3. Crear sala grupal con ambos agentes
  await page.click('button:has-text("+ Sala grupal")');
  await page.fill('input[placeholder="Nombre de la sala grupal..."]', "Sala E2E");
  const checkboxes = page.locator('form input[type="checkbox"]');
  const count = await checkboxes.count();
  for (let i = 0; i < count; i++) {
    const labelText = await checkboxes.nth(i).locator("..").innerText();
    if (labelText.includes("@investigador") || labelText.includes("@operador")) {
      await checkboxes.nth(i).check();
    }
  }
  await page.click('button:has-text("Crear sala grupal")');
  await expect(page.getByText("Sala E2E · Sala grupal")).toBeVisible();

  // 4. Enviar mensaje mencionando a @investigador y verificar respuesta real del worker vía SSE
  await page.fill(
    'input[placeholder*="Escribí usando @slug"]',
    "@investigador hola desde Playwright"
  );
  await page.click('button:has-text("Enviar")');
  await expect(page.getByText("[Mock mock-default] Recibido: @investigador hola desde Playwright")).toBeVisible({
    timeout: 15_000,
  });

  // 5. Publicar nota en Board y verificar Activity & Metrics
  await page.click('button:has-text("Board (")');
  await page.fill(
    'input[placeholder*="Título de la nota"]',
    "Hallazgo Playwright"
  );
  await page.fill('textarea[placeholder*="Hallazgo"]', "Verificado en navegador real.");
  await page.click('button:has-text("Publicar nota")');
  await expect(page.getByText("Hallazgo Playwright")).toBeVisible();

  await page.click('button:has-text("Activity & Metrics")');
  await expect(page.getByText("Total Corridas")).toBeVisible();
  await expect(page.getByText("Traza de Ejecuciones y Tool Calls")).toBeVisible();
});
