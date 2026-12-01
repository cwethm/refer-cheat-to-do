<?php
declare(strict_types=1);

namespace App\Test\TestCase\Controller;

use Cake\TestSuite\IntegrationTestTrait;
use Cake\TestSuite\TestCase;

class PagesControllerTest extends TestCase
{
    use IntegrationTestTrait;

    public function testAppPageServesTheAccessibleSameOriginClient(): void
    {
        $this->get('/app');

        $this->assertResponseOk();
        $this->assertContentType('text/html');
        $this->assertMatchesRegularExpression(
            '/<meta name="csrf-token" content="[A-Za-z0-9+\/=]+">/',
            $this->responseBody(),
        );
        $this->assertResponseContains('<html lang="en">');
        $this->assertResponseContains('href="#main-content"');
        $this->assertResponseContains('aria-label="Workspace views"');
        $this->assertResponseContains('id="login-form"');
        $this->assertResponseContains('id="password-change-form"');
        $this->assertResponseContains('data-view="share-tasks"');
        $this->assertResponseContains('data-view="account"');
        $this->assertResponseNotContains('data-view="projects"');
        $this->assertResponseNotContains('book.cakephp.org');
        $this->assertResponseContains('src="/js/app.mjs?');
        $this->assertResponseContains('href="/css/app.css?');
    }

    public function testReferenceMutationsRequireCsrfToken(): void
    {
        $this->configRequest([
            'headers' => ['Accept' => 'application/json', 'Content-Type' => 'application/json'],
        ]);
        $this->post('/api/reference-cards', '{"title":"Missing token"}');

        $this->assertResponseCode(403);
    }

    public function testAppPageDoesNotLoadThirdPartyScriptsOrFonts(): void
    {
        $this->get('/app');

        $this->assertResponseOk();
        $this->assertResponseNotContains('https://');
        $this->assertResponseNotContains('http://');
    }
}
