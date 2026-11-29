<?php
declare(strict_types=1);

namespace App\Test\TestCase\Controller\Api;

use App\Test\TestCase\SignedInSessionTrait;
use Cake\Core\Configure;
use Cake\TestSuite\IntegrationTestTrait;
use Cake\TestSuite\TestCase;

class ShareControllerTest extends TestCase
{
    use IntegrationTestTrait;
    use SignedInSessionTrait;

    /**
     * @var list<string>
     */
    protected array $fixtures = ['app.Users'];

    protected function setUp(): void
    {
        parent::setUp();
        Configure::write('Share', ['source' => 'local', 'local_path' => ROOT . '/samples/RCT-test']);
        $this->configRequest(['headers' => ['Accept' => 'application/json']]);
    }

    public function testAnonymousIsRejected(): void
    {
        $this->get('/api/share/index');
        $this->assertResponseCode(401);

        $this->get('/api/share/records/th-0001');
        $this->assertResponseCode(401);
    }

    public function testIndexReturnsEnvelope(): void
    {
        $this->signIn(1);

        $this->get('/api/share/index');

        $this->assertResponseOk();
        $body = json_decode((string)$this->_response->getBody(), true);
        $this->assertCount(3, $body['data']['tasks']);
        $this->assertCount(2, $body['data']['threads']);
    }

    public function testRecordReturnsBody(): void
    {
        $this->signIn(1);

        $this->get('/api/share/records/th-0001');

        $this->assertResponseOk();
        $body = json_decode((string)$this->_response->getBody(), true);
        $this->assertSame('th-0001', $body['data']['record']['id']);
        $this->assertStringContainsString('rct:prompt', $body['data']['body']);
    }

    public function testMalformedAndUnknownIdsAreNotFound(): void
    {
        $this->signIn(1);

        foreach (['..%2Findex', 'q-0001', 't-9999'] as $id) {
            $this->get('/api/share/records/' . $id);
            $this->assertResponseCode(404);
        }
    }

    public function testUnreachableShareIsServiceUnavailableWithoutDetails(): void
    {
        $this->signIn(1);
        Configure::write('Share', ['source' => 'local', 'local_path' => '/nonexistent/share']);

        $this->get('/api/share/index');

        $this->assertResponseCode(503);
        $body = json_decode((string)$this->_response->getBody(), true);
        $this->assertSame('SERVICE_UNAVAILABLE', $body['error']['code']);
        $this->assertStringNotContainsString('/nonexistent', (string)$this->_response->getBody());
    }
}
