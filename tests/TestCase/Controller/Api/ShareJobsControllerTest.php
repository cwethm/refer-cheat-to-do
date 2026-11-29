<?php
declare(strict_types=1);

namespace App\Test\TestCase\Controller\Api;

use App\Test\TestCase\Share\TemporaryShareTrait;
use App\Test\TestCase\SignedInSessionTrait;
use Cake\Core\Configure;
use Cake\Http\Middleware\CsrfProtectionMiddleware;
use Cake\TestSuite\IntegrationTestTrait;
use Cake\TestSuite\TestCase;
use PHPUnit\Framework\Attributes\DataProvider;

class ShareJobsControllerTest extends TestCase
{
    use IntegrationTestTrait;
    use SignedInSessionTrait;
    use TemporaryShareTrait;

    private const URL = '/api/share/jobs';

    private string $csrfToken;

    private string $root;

    /**
     * @var list<string>
     */
    protected array $fixtures = ['app.Users', 'app.RateLimitHits'];

    protected function setUp(): void
    {
        parent::setUp();
        $this->root = $this->copyShare();
        $this->addPendingProposal($this->root);
        Configure::write('Share', ['source' => 'local', 'local_path' => $this->root]);
        $this->csrfToken = (new CsrfProtectionMiddleware())->createToken();
        $this->cookie('csrfToken', $this->csrfToken);
    }

    /**
     * @param array<string, mixed>|string $body
     */
    private function postJson(
        array|string $body,
        bool $withCsrf = true,
        string $contentType = 'application/json',
        string $url = self::URL,
    ): void {
        $headers = ['Accept' => 'application/json', 'Content-Type' => $contentType];
        if ($withCsrf) {
            $headers['X-CSRF-Token'] = $this->csrfToken;
        }
        $this->configRequest(['headers' => $headers]);
        $this->post($url, is_string($body) ? $body : (string)json_encode($body));
    }

    /**
     * @return array<string, mixed>
     */
    private function payload(): array
    {
        return json_decode((string)$this->_response->getBody(), true);
    }

    public function testAnonymousIsRejectedAndNothingIsWritten(): void
    {
        $this->postJson(['kind' => 'apply', 'target' => 'p-0002']);

        $this->assertResponseCode(401);
        $this->assertCount(2, $this->jobFiles($this->root));
    }

    public function testRequestWithoutCsrfTokenIsRejectedAndNothingIsWritten(): void
    {
        $this->signIn(1);

        $this->postJson(['kind' => 'apply', 'target' => 'p-0002'], false);

        $this->assertResponseCode(403);
        $this->assertCount(2, $this->jobFiles($this->root));
    }

    public function testJsonExtensionDoesNotBypassCsrfAndNothingIsWritten(): void
    {
        $this->signIn(1);

        $this->postJson(['kind' => 'apply', 'target' => 'p-0002'], false, 'application/json', self::URL . '.json');

        $this->assertResponseCode(403);
        $this->assertCount(2, $this->jobFiles($this->root));
    }

    public function testQueuesAJobAndReturnsTheEnvelope(): void
    {
        $this->signIn(1);

        $this->postJson(['kind' => 'edit', 'target' => 't-0001', 'action' => 'set_status', 'from' => 'open', 'to' => 'done']);

        $this->assertResponseCode(201);
        $this->assertSame(['data' => ['id' => 'j-0004', 'kind' => 'edit', 'status' => 'queued']], $this->payload());
        $file = (string)file_get_contents($this->root . '/jobs/j-0004.md');
        $this->assertStringStartsWith("---\nschema: 1\ntype: job\nid: j-0004\nkind: edit\ntarget: t-0001\n", $file);
        $this->assertStringContainsString("action: set_status\nfrom: open\nto: done\nstatus: queued\n", $file);
        $this->assertMatchesRegularExpression('/\ncreated: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\nupdated: /', $file);
        $this->assertStringEndsWith("\nlease_until: null\nattempts: 0\nby: owner\n---\n", $file);
        $this->assertCount(3, $this->jobFiles($this->root));
    }

    public function testEachKindIsAccepted(): void
    {
        $this->signIn(1);
        $bodies = [
            ['kind' => 'apply', 'target' => 'p-0002'],
            ['kind' => 'reject', 'target' => 'p-0002'],
            ['kind' => 'edit', 'target' => 'th-0001', 'action' => 'append_note', 'text' => 'A note'],
            ['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'A question'],
        ];

        foreach ($bodies as $index => $body) {
            $this->postJson($body);
            $this->assertResponseCode(201);
            $this->assertSame('j-' . sprintf('%04d', 4 + $index), $this->payload()['data']['id']);
        }

        $this->assertCount(6, $this->jobFiles($this->root));
    }

    /**
     * @return array<string, array{string|array<string, mixed>, int, string, string}>
     */
    public static function rejectedBodies(): array
    {
        return [
            'unknown field' => [['kind' => 'apply', 'target' => 'p-0002', 'path' => 'x'], 400, 'BAD_REQUEST', '"path"'],
            'bad kind' => [['kind' => 'delete', 'target' => 'p-0002'], 400, 'BAD_REQUEST', '"kind"'],
            'bad target for kind' => [['kind' => 'apply', 'target' => 't-0001'], 400, 'BAD_REQUEST', '"target"'],
            'empty note' => [['kind' => 'prompt', 'target' => 'th-0001', 'text' => '  '], 400, 'BAD_REQUEST', '"text"'],
            'long note' => [
                ['kind' => 'edit', 'target' => 't-0001', 'action' => 'append_note', 'text' => str_repeat('x', 2001)],
                400,
                'BAD_REQUEST',
                '"text"',
            ],
            'malformed json' => ['{"kind":', 400, 'BAD_REQUEST', ''],
            'json list' => ['["apply"]', 400, 'BAD_REQUEST', 'object'],
            'unknown target' => [['kind' => 'apply', 'target' => 'p-9999'], 404, 'NOT_FOUND', ''],
            'decided proposal' => [['kind' => 'reject', 'target' => 'p-0001'], 409, 'CONFLICT', 'pending'],
        ];
    }

    /**
     * @param array<string, mixed>|string $body
     */
    #[DataProvider('rejectedBodies')]
    public function testInvalidRequestsWriteNothing(array|string $body, int $status, string $code, string $message): void
    {
        $this->signIn(1);

        $this->postJson($body);

        $this->assertResponseCode($status);
        $error = $this->payload()['error'];
        $this->assertSame($code, $error['code']);
        $this->assertStringContainsString($message, $error['message']);
        $this->assertCount(2, $this->jobFiles($this->root));
    }

    public function testBodyThatIsNotJsonIsRejected(): void
    {
        $this->signIn(1);

        $this->postJson('kind=apply&target=p-0002', true, 'application/x-www-form-urlencoded');

        $this->assertResponseCode(400);
        $this->assertCount(2, $this->jobFiles($this->root));
    }

    public function testRateLimitIsPerUserAndCountsQueuedJobs(): void
    {
        Configure::write('RateLimit.share_job_account', ['limit' => 2, 'window' => 3600]);
        $this->signIn(1);

        $this->postJson(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'one']);
        $this->assertResponseCode(201);
        $this->postJson(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'bad', 'extra' => 1]);
        $this->assertResponseCode(400);
        $this->postJson(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'two']);
        $this->assertResponseCode(201);

        $this->postJson(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'three']);

        $this->assertResponseCode(429);
        $this->assertSame('TOO_MANY_REQUESTS', $this->payload()['error']['code']);
        $this->assertHeader('Retry-After', '3600');
        $this->assertCount(4, $this->jobFiles($this->root));
    }

    public function testUnreachableShareIsServiceUnavailableWithoutDetails(): void
    {
        $this->signIn(1);
        Configure::write('Share', ['source' => 'local', 'local_path' => '/nonexistent/share']);

        $this->postJson(['kind' => 'apply', 'target' => 'p-0002']);

        $this->assertResponseCode(503);
        $this->assertSame('SERVICE_UNAVAILABLE', $this->payload()['error']['code']);
        $this->assertStringNotContainsString('/nonexistent', (string)$this->_response->getBody());
    }

    public function testShareWithoutJobsFolderIsUnavailable(): void
    {
        $this->signIn(1);
        rename($this->root . '/jobs', $this->root . '/jobs-gone');

        $this->postJson(['kind' => 'apply', 'target' => 'p-0002']);

        $this->assertResponseCode(503);
        $this->assertDirectoryDoesNotExist($this->root . '/jobs');
    }

    public function testMisconfiguredWebDavShareIsUnavailableWithoutLeakingSettings(): void
    {
        $this->signIn(1);
        Configure::write('Share', [
            'source' => 'webdav',
            'webdav_base_url' => 'https://secret-host.example/dav',
            'webdav_user' => 'bot',
            'webdav_root' => 'Private',
            'password_file' => '/nonexistent/password',
        ]);

        $this->postJson(['kind' => 'apply', 'target' => 'p-0002']);

        $this->assertResponseCode(503);
        $body = (string)$this->_response->getBody();
        $this->assertStringNotContainsString('secret-host', $body);
        $this->assertStringNotContainsString('/nonexistent', $body);
    }
}
