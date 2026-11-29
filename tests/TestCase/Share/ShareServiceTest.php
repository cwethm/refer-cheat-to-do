<?php
declare(strict_types=1);

namespace App\Test\TestCase\Share;

use App\Share\LocalShareSource;
use App\Share\ShareService;
use App\Share\ShareSource;
use App\Share\ShareUnavailableException;
use App\Share\WebDavShareSource;
use Cake\Http\Client;
use Cake\Http\Client\Response;
use Cake\Http\Exception\NotFoundException;
use Cake\TestSuite\TestCase;
use PHPUnit\Framework\Attributes\DataProvider;

class ShareServiceTest extends TestCase
{
    private function samples(): string
    {
        return ROOT . '/samples/RCT-test';
    }

    private function service(): ShareService
    {
        return new ShareService(new LocalShareSource($this->samples()));
    }

    public function testIndexListsSampleRecords(): void
    {
        $index = $this->service()->index();

        $this->assertCount(3, $index['tasks']);
        $this->assertCount(2, $index['threads']);
        $this->assertCount(1, $index['proposals']);
    }

    public function testRecordReturnsBodyWithoutFrontMatter(): void
    {
        $result = $this->service()->record('th-0001');

        $this->assertSame('th-0001', $result['record']['id']);
        $this->assertStringNotContainsString('schema: 1', $result['body']);
        $this->assertStringContainsString('rct:prompt', $result['body']);
        $this->assertFalse($result['stale']);
    }

    public function testChangedFileIsMarkedStale(): void
    {
        $source = new class ($this->samples()) implements ShareSource {
            private LocalShareSource $inner;

            public function __construct(string $root)
            {
                $this->inner = new LocalShareSource($root);
            }

            public function read(string $path): ?string
            {
                $contents = $this->inner->read($path);

                return str_starts_with($path, 'threads/') && $contents !== null ? $contents . "\nedited" : $contents;
            }
        };

        $this->assertTrue((new ShareService($source))->record('th-0001')['stale']);
    }

    /**
     * @return array<string, array{string}>
     */
    public static function badIds(): array
    {
        return [
            'traversal' => ['../index'],
            'unknown prefix' => ['q-0001'],
            'job has no detail' => ['j-0001'],
            'missing' => ['t-9999'],
            'short' => ['t-1'],
        ];
    }

    #[DataProvider('badIds')]
    public function testBadIdsAreNotFound(string $id): void
    {
        $this->expectException(NotFoundException::class);

        $this->service()->record($id);
    }

    public function testIndexPathOutsideAllowedFoldersIsRefused(): void
    {
        $source = new class implements ShareSource {
            public function read(string $path): ?string
            {
                if ($path === 'index.json') {
                    return (string)json_encode(['schema' => 1, 'tasks' => [
                        ['id' => 't-0001', 'path' => '../secret.md'],
                    ]]);
                }

                return "---\nschema: 1\n---\nsecret";
            }
        };

        $this->expectException(NotFoundException::class);
        (new ShareService($source))->record('t-0001');
    }

    public function testMissingOrUnsupportedIndexIsNotReady(): void
    {
        $source = new class implements ShareSource {
            public function read(string $path): ?string
            {
                return (string)json_encode(['schema' => 2]);
            }
        };

        $this->expectException(ShareUnavailableException::class);
        (new ShareService($source))->index();
    }

    public function testLocalSourceRefusesPathsOutsideRoot(): void
    {
        $this->assertNull((new LocalShareSource($this->samples()))->read('../../composer.json'));
    }

    /**
     * @param list<\Cake\Http\Client\Response> $responses
     */
    private function webDavClient(array $responses): Client
    {
        return new class ($responses) extends Client {
            /**
             * @var list<string>
             */
            public array $urls = [];
            /**
             * @var array<string, mixed>
             */
            public array $lastOptions = [];

            /**
             * @param list<\Cake\Http\Client\Response> $responses
             */
            public function __construct(private array $responses)
            {
                parent::__construct();
            }

            public function get(string $url, array|string $data = [], array $options = []): Response
            {
                $this->urls[] = $url;
                $this->lastOptions = $options;

                return array_shift($this->responses);
            }
        };
    }

    public function testWebDavReadsWithBasicAuthAndMapsFailures(): void
    {
        $client = $this->webDavClient([
            new Response(['HTTP/1.1 200 OK'], 'hello'),
            new Response(['HTTP/1.1 404 Not Found'], ''),
        ]);
        $source = new WebDavShareSource(
            $client,
            'https://cloud.example/dav/files/bot',
            'bot',
            'secret',
            'Share/RCT test',
        );

        $this->assertSame('hello', $source->read('tasks/t-0001-a.md'));
        $this->assertSame('https://cloud.example/dav/files/bot/Share/RCT%20test/tasks/t-0001-a.md', $client->urls[0]);
        $this->assertSame(['username' => 'bot', 'password' => 'secret'], $client->lastOptions['auth']);
        $this->assertNull($source->read('tasks/t-0002-b.md'));
    }

    public function testWebDavServerErrorIsUnavailableWithoutLeakingDetails(): void
    {
        $client = $this->webDavClient([new Response(['HTTP/1.1 401 Unauthorized'], 'secret-detail')]);
        $source = new WebDavShareSource($client, 'https://c.example', 'bot', 'pw', '');

        try {
            $source->read('index.json');
            $this->fail('Expected an exception.');
        } catch (ShareUnavailableException $exception) {
            $this->assertSame('The share is unavailable.', $exception->getMessage());
        }
    }
}
