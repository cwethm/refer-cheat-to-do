<?php
declare(strict_types=1);

namespace App\Test\TestCase\Share;

use App\Share\LocalShareSource;
use App\Share\ShareJobService;
use App\Share\ShareService;
use App\Share\ShareUnavailableException;
use App\Share\WebDavShareSink;
use Cake\Http\Client;
use Cake\Http\Client\Response;
use Cake\TestSuite\TestCase;
use DateTimeImmutable;
use Psr\Http\Message\RequestInterface;
use RuntimeException;
use Throwable;

class WebDavShareSinkTest extends TestCase
{
    private const BASE = 'https://cloud.example/remote.php/dav/files/bot';

    /**
     * A client that answers from a queue and records every request. An entry that is an exception is thrown.
     *
     * @param list<\Cake\Http\Client\Response|\Throwable> $responses
     */
    private function client(array $responses): Client
    {
        return new class ($responses) extends Client {
            /**
             * @var list<\Psr\Http\Message\RequestInterface>
             */
            public array $requests = [];
            /**
             * @var array<string, mixed>
             */
            public array $lastOptions = [];

            /**
             * @param list<\Cake\Http\Client\Response|\Throwable> $responses
             */
            public function __construct(private array $responses)
            {
                parent::__construct();
            }

            public function send(RequestInterface $request, array $options = []): Response
            {
                $this->requests[] = $request;
                $this->lastOptions = $options;
                $next = array_shift($this->responses);
                if ($next instanceof Throwable) {
                    throw $next;
                }

                return $next;
            }
        };
    }

    private function sink(Client $client): WebDavShareSink
    {
        return new WebDavShareSink($client, self::BASE, 'bot', 'sup3r-secret', 'Share/RCT test');
    }

    private function listing(string ...$hrefs): Response
    {
        $entries = '';
        foreach ($hrefs as $href) {
            $entries .= '<d:response><d:href>' . $href . '</d:href><d:propstat><d:prop><d:resourcetype/></d:prop>'
                . '<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>';
        }

        return new Response(
            ['HTTP/1.1 207 Multi-Status'],
            '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">' . $entries . '</d:multistatus>',
        );
    }

    public function testListsJobFilesWithAuthDepthAndEncodedPath(): void
    {
        $dir = '/remote.php/dav/files/bot/Share/RCT%20test/jobs/';
        $client = $this->client([$this->listing(
            $dir,
            $dir . 'j-0001-thread-prompt.md',
            $dir . 'j-0003.md',
            $dir . 'j-0004%20copy.md',
            $dir . 'archive/',
        )]);

        $names = $this->sink($client)->listJobs();

        $this->assertSame(['j-0001-thread-prompt.md', 'j-0003.md', 'j-0004 copy.md'], $names);
        $request = $client->requests[0];
        $this->assertSame('PROPFIND', $request->getMethod());
        $this->assertSame(self::BASE . '/Share/RCT%20test/jobs/', (string)$request->getUri());
        $this->assertSame('1', $request->getHeaderLine('Depth'));
        $this->assertSame('Basic ' . base64_encode('bot:sup3r-secret'), $request->getHeaderLine('Authorization'));
        $this->assertSame(10, $client->lastOptions['timeout']);
        $this->assertSame(false, $client->lastOptions['redirect']);
    }

    public function testListingFailuresAreUnavailable(): void
    {
        foreach (
            [
            new Response(['HTTP/1.1 404 Not Found'], ''),
            new Response(['HTTP/1.1 401 Unauthorized'], ''),
            new Response(['HTTP/1.1 207 Multi-Status'], '<not xml'),
            new Response(['HTTP/1.1 207 Multi-Status'], '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'),
            ] as $response
        ) {
            try {
                $this->sink($this->client([$response]))->listJobs();
                $this->fail('Expected the share to be unavailable.');
            } catch (ShareUnavailableException $exception) {
                $this->assertSame('The share is unavailable.', $exception->getMessage());
            }
        }
    }

    public function testCreateSendsPutWithIfNoneMatch(): void
    {
        $client = $this->client([new Response(['HTTP/1.1 201 Created'], '')]);

        $this->assertTrue($this->sink($client)->createJob('j-0310.md', "---\nid: j-0310\n---\nbody\n"));

        $request = $client->requests[0];
        $this->assertSame('PUT', $request->getMethod());
        $this->assertSame(self::BASE . '/Share/RCT%20test/jobs/j-0310.md', (string)$request->getUri());
        $this->assertSame('*', $request->getHeaderLine('If-None-Match'));
        $this->assertSame('Basic ' . base64_encode('bot:sup3r-secret'), $request->getHeaderLine('Authorization'));
        $this->assertSame("---\nid: j-0310\n---\nbody\n", (string)$request->getBody());
    }

    public function testPreconditionFailedMeansTheNameIsTaken(): void
    {
        $client = $this->client([new Response(['HTTP/1.1 412 Precondition Failed'], '')]);

        $this->assertFalse($this->sink($client)->createJob('j-0310.md', 'x'));
    }

    public function testRefusedOrBrokenWritesAreUnavailableWithoutLeakingDetails(): void
    {
        $failures = [
            new Response(['HTTP/1.1 401 Unauthorized'], 'sup3r-secret cloud.example'),
            new Response(['HTTP/1.1 403 Forbidden'], ''),
            new Response(['HTTP/1.1 409 Conflict'], ''),
            new Response(['HTTP/1.1 204 No Content'], ''),
            new Response(['HTTP/1.1 500 Server Error'], ''),
            new RuntimeException('cURL error 28: timed out for https://cloud.example/remote.php sup3r-secret'),
        ];
        foreach ($failures as $failure) {
            try {
                $this->sink($this->client([$failure]))->createJob('j-0310.md', 'x');
                $this->fail('Expected the share to be unavailable.');
            } catch (ShareUnavailableException $exception) {
                $this->assertSame('The share is unavailable.', $exception->getMessage());
                $this->assertStringNotContainsString('cloud.example', $exception->getMessage());
                $this->assertStringNotContainsString('sup3r-secret', $exception->getMessage());
            }
        }
    }

    public function testRefusesNamesOtherThanJobFiles(): void
    {
        $client = $this->client([]);

        foreach (['../index.json', 'j-0310.md/../../x', 'tasks/t-0001.md', 'j-1.md'] as $name) {
            try {
                $this->sink($client)->createJob($name, 'x');
                $this->fail('Expected a refusal for ' . $name);
            } catch (ShareUnavailableException) {
                $this->assertSame([], $client->requests);
            }
        }
    }

    public function testJobServiceRetriesWithTheNextIdAfterPreconditionFailed(): void
    {
        $root = ROOT . '/samples/RCT-test';
        $client = $this->client([
            $this->listing('/x/jobs/', '/x/jobs/j-0001.md', '/x/jobs/j-0003-escalate.md'),
            new Response(['HTTP/1.1 412 Precondition Failed'], ''),
            new Response(['HTTP/1.1 201 Created'], ''),
        ]);
        $service = new ShareJobService(
            new ShareService(new LocalShareSource($root)),
            $this->sink($client),
            static fn(): DateTimeImmutable => new DateTimeImmutable('2026-11-29T12:00:00+00:00'),
        );

        $result = $service->create(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'Why?']);

        $this->assertSame(['id' => 'j-0005', 'kind' => 'prompt', 'status' => 'queued'], $result);
        $this->assertCount(3, $client->requests);
        $this->assertStringEndsWith('/jobs/j-0004.md', (string)$client->requests[1]->getUri());
        $this->assertStringEndsWith('/jobs/j-0005.md', (string)$client->requests[2]->getUri());
        $this->assertStringContainsString("id: j-0005\n", (string)$client->requests[2]->getBody());
        $this->assertStringContainsString("prompt: q-0005\n", (string)$client->requests[2]->getBody());
    }

    public function testJobServiceStopsAfterFiveCollisions(): void
    {
        $responses = [$this->listing('/x/jobs/', '/x/jobs/j-0001.md')];
        for ($i = 0; $i < 6; $i++) {
            $responses[] = new Response(['HTTP/1.1 412 Precondition Failed'], '');
        }
        $client = $this->client($responses);
        $service = new ShareJobService(
            new ShareService(new LocalShareSource(ROOT . '/samples/RCT-test')),
            $this->sink($client),
        );

        try {
            $service->create(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'Why?']);
            $this->fail('Expected the share to be reported busy.');
        } catch (ShareUnavailableException) {
            // 1 listing + 5 puts, then it gives up.
            $this->assertCount(6, $client->requests);
        }
    }
}
