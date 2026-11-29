<?php
declare(strict_types=1);

namespace App\Test\TestCase\Share;

use App\Share\LocalShareSink;
use App\Share\LocalShareSource;
use App\Share\ShareJobService;
use App\Share\ShareService;
use App\Share\ShareSink;
use App\Share\ShareUnavailableException;
use Cake\Http\Exception\BadRequestException;
use Cake\Http\Exception\ConflictException;
use Cake\Http\Exception\NotFoundException;
use Cake\TestSuite\TestCase;
use DateTimeImmutable;
use PHPUnit\Framework\Attributes\DataProvider;
use Throwable;

class ShareJobServiceTest extends TestCase
{
    use TemporaryShareTrait;

    private const HEADER_TAIL = "status: queued\ncreated: 2026-11-29T12:00:00Z\nupdated: 2026-11-29T12:00:00Z\n"
        . "lease_until: null\nattempts: 0\nby: owner\n---\n";

    private function service(string $root, ?ShareSink $sink = null): ShareJobService
    {
        return new ShareJobService(
            new ShareService(new LocalShareSource($root)),
            $sink ?? new LocalShareSink($root),
            static fn(): DateTimeImmutable => new DateTimeImmutable('2026-11-29T12:00:00+00:00'),
        );
    }

    public function testApplyWritesExactJobFile(): void
    {
        $root = $this->copyShare();
        $this->addPendingProposal($root);

        $result = $this->service($root)->create(['kind' => 'apply', 'target' => 'p-0002']);

        $this->assertSame(['id' => 'j-0004', 'kind' => 'apply', 'status' => 'queued'], $result);
        $this->assertSame(
            "---\nschema: 1\ntype: job\nid: j-0004\nkind: apply\ntarget: p-0002\n" . self::HEADER_TAIL,
            file_get_contents($root . '/jobs/j-0004.md'),
        );
        $this->assertSame(
            ['j-0001-thread-prompt.md', 'j-0003-escalate-facilitation.md', 'j-0004.md'],
            $this->jobFiles($root),
        );
    }

    public function testRejectWritesRejectKind(): void
    {
        $root = $this->copyShare();
        $this->addPendingProposal($root);

        $this->service($root)->create(['kind' => 'reject', 'target' => 'p-0002']);

        $this->assertStringContainsString("kind: reject\ntarget: p-0002\nstatus: queued\n", (string)file_get_contents($root . '/jobs/j-0004.md'));
    }

    public function testSetStatusOnTaskAndThread(): void
    {
        $root = $this->copyShare();
        $service = $this->service($root);

        $service->create(['kind' => 'edit', 'target' => 't-0001', 'action' => 'set_status', 'from' => 'open', 'to' => 'done']);
        $service->create(['kind' => 'edit', 'target' => 'th-0001', 'action' => 'set_status', 'from' => 'active', 'to' => 'parked']);

        $this->assertSame(
            "---\nschema: 1\ntype: job\nid: j-0004\nkind: edit\ntarget: t-0001\naction: set_status\n"
            . "from: open\nto: done\n" . self::HEADER_TAIL,
            file_get_contents($root . '/jobs/j-0004.md'),
        );
        $this->assertStringContainsString(
            "id: j-0005\nkind: edit\ntarget: th-0001\naction: set_status\nfrom: active\nto: parked\nstatus: queued\n",
            (string)file_get_contents($root . '/jobs/j-0005.md'),
        );
    }

    public function testAppendNoteKeepsTextInBodyOnly(): void
    {
        $root = $this->copyShare();

        $this->service($root)->create(['kind' => 'edit', 'target' => 't-0002', 'action' => 'append_note', 'text' => "  Call Sam.\r\nThen email.  "]);

        $this->assertSame(
            "---\nschema: 1\ntype: job\nid: j-0004\nkind: edit\ntarget: t-0002\naction: append_note\n"
            . self::HEADER_TAIL . "Call Sam.\nThen email.\n",
            file_get_contents($root . '/jobs/j-0004.md'),
        );
    }

    public function testPromptJobCarriesMatchingPromptId(): void
    {
        $root = $this->copyShare();

        $this->service($root)->create(['kind' => 'prompt', 'target' => 'th-0002', 'text' => 'What next?']);

        $this->assertSame(
            "---\nschema: 1\ntype: job\nid: j-0004\nkind: prompt\ntarget: th-0002\nprompt: q-0004\n"
            . self::HEADER_TAIL . "What next?\n",
            file_get_contents($root . '/jobs/j-0004.md'),
        );
    }

    public function testYamlAndFrontMatterMarkersInTextStayInTheBody(): void
    {
        $root = $this->copyShare();
        $text = "---\nstatus: done\nkind: apply\ntarget: p-9999\n---\n# not a heading\n<script>alert(1)</script>";

        $this->service($root)->create(['kind' => 'edit', 'target' => 't-0001', 'action' => 'append_note', 'text' => $text]);

        $file = (string)file_get_contents($root . '/jobs/j-0004.md');
        $this->assertSame(1, preg_match('/\A---\n(.*?)\n---\n(.*)\z/s', $file, $parts));
        $this->assertSame(
            "schema: 1\ntype: job\nid: j-0004\nkind: edit\ntarget: t-0001\naction: append_note\n"
            . rtrim(self::HEADER_TAIL, "-\n"),
            $parts[1],
        );
        $this->assertSame($text . "\n", $parts[2]);
    }

    public function testControlCharactersAreRemovedAndTabsAndNewlinesKept(): void
    {
        $root = $this->copyShare();

        $this->service($root)->create([
            'kind' => 'prompt',
            'target' => 'th-0001',
            'text' => "a\0b\x07c\x1b[31m\td\x7fe\u{0085}f\rg\n\nh",
        ]);

        $this->assertStringEndsWith("---\nabc[31m\tdef\ng\n\nh\n", (string)file_get_contents($root . '/jobs/j-0004.md'));
    }

    public function testTextLimitsCountCharacters(): void
    {
        $root = $this->copyShare();
        $service = $this->service($root);

        $service->create(['kind' => 'edit', 'target' => 't-0001', 'action' => 'append_note', 'text' => str_repeat('é', 2000)]);
        $service->create(['kind' => 'prompt', 'target' => 'th-0001', 'text' => str_repeat('é', 4000)]);
        $this->assertCount(4, $this->jobFiles($root));

        foreach (
            [
            ['kind' => 'edit', 'target' => 't-0001', 'action' => 'append_note', 'text' => str_repeat('a', 2001)],
            ['kind' => 'prompt', 'target' => 'th-0001', 'text' => str_repeat('a', 4001)],
            ] as $request
        ) {
            try {
                $service->create($request);
                $this->fail('Expected a 400.');
            } catch (BadRequestException $exception) {
                $this->assertStringContainsString('"text"', $exception->getMessage());
            }
        }
        $this->assertCount(4, $this->jobFiles($root));
    }

    /**
     * @return array<string, array{array<mixed>, class-string<\Throwable>, string}>
     */
    public static function rejectedRequests(): array
    {
        $note = ['kind' => 'edit', 'target' => 't-0001', 'action' => 'append_note', 'text' => 'x'];
        $status = ['kind' => 'edit', 'target' => 't-0001', 'action' => 'set_status', 'from' => 'open', 'to' => 'done'];

        return [
            'not an object' => [['apply', 'p-0002'], BadRequestException::class, 'JSON object'],
            'no kind' => [['target' => 'p-0002'], BadRequestException::class, '"kind"'],
            'unknown kind' => [['kind' => 'escalate', 'target' => 'th-0001'], BadRequestException::class, '"kind"'],
            'kind not a string' => [['kind' => ['apply'], 'target' => 'p-0002'], BadRequestException::class, '"kind"'],
            'no target' => [['kind' => 'apply'], BadRequestException::class, '"target"'],
            'task id for apply' => [['kind' => 'apply', 'target' => 't-0001'], BadRequestException::class, '"target"'],
            'proposal id for edit' => [['target' => 'p-0002'] + $status, BadRequestException::class, '"target"'],
            'task id for prompt' => [['kind' => 'prompt', 'target' => 't-0001', 'text' => 'x'], BadRequestException::class, '"target"'],
            'path as target' => [['kind' => 'apply', 'target' => '../jobs/j-0001'], BadRequestException::class, '"target"'],
            'extra field on apply' => [['kind' => 'apply', 'target' => 'p-0002', 'path' => 'x'], BadRequestException::class, '"path"'],
            'text on apply' => [['kind' => 'apply', 'target' => 'p-0002', 'text' => 'x'], BadRequestException::class, '"text"'],
            'extra field on note' => [$note + ['to' => 'done'], BadRequestException::class, '"to"'],
            'text on set_status' => [$status + ['text' => 'x'], BadRequestException::class, '"text"'],
            'extra field on prompt' => [['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'x', 'by' => 'ai'], BadRequestException::class, '"by"'],
            'no action' => [['kind' => 'edit', 'target' => 't-0001'], BadRequestException::class, '"action"'],
            'unknown action' => [['action' => 'delete'] + $note, BadRequestException::class, '"action"'],
            'status for the wrong type' => [['from' => 'active', 'to' => 'parked'] + $status, BadRequestException::class, '"from"'],
            'thread status on task' => [['to' => 'parked'] + $status, BadRequestException::class, '"to"'],
            'same status' => [['to' => 'open'] + $status, BadRequestException::class, 'differ'],
            'missing from' => [array_diff_key($status, ['from' => 1]), BadRequestException::class, '"from"'],
            'missing text' => [array_diff_key($note, ['text' => 1]), BadRequestException::class, '"text"'],
            'empty text' => [['text' => ''] + $note, BadRequestException::class, '"text"'],
            'blank text' => [['text' => " \n\t "] + $note, BadRequestException::class, '"text"'],
            'control-only text' => [['text' => "\0\x07"] + $note, BadRequestException::class, '"text"'],
            'invalid utf-8' => [['text' => "\xff\xfe"] + $note, BadRequestException::class, 'UTF-8'],
            'text not a string' => [['text' => 5] + $note, BadRequestException::class, '"text"'],
            'unknown proposal' => [['kind' => 'apply', 'target' => 'p-9999'], NotFoundException::class, ''],
            'unknown task' => [['target' => 't-9999'] + $note, NotFoundException::class, ''],
            'unknown thread' => [['kind' => 'prompt', 'target' => 'th-9999', 'text' => 'x'], NotFoundException::class, ''],
            'proposal already decided' => [['kind' => 'reject', 'target' => 'p-0001'], ConflictException::class, 'pending'],
        ];
    }

    /**
     * @param array<mixed> $request
     * @param class-string<\Throwable> $exception
     */
    #[DataProvider('rejectedRequests')]
    public function testRejectedRequestsWriteNothing(array $request, string $exception, string $message): void
    {
        $root = $this->copyShare();
        $this->addPendingProposal($root);
        $before = $this->jobFiles($root);

        try {
            $this->service($root)->create($request);
            $this->fail('Expected ' . $exception);
        } catch (Throwable $caught) {
            $this->assertInstanceOf($exception, $caught);
            $this->assertStringContainsString($message, $caught->getMessage());
        }

        $this->assertSame($before, $this->jobFiles($root));
    }

    public function testUnknownFieldNameIsNotEchoedWhenUnsafe(): void
    {
        $root = $this->copyShare();

        try {
            $this->service($root)->create(['kind' => 'apply', 'target' => 'p-0001', "<b>\n" => 1]);
            $this->fail('Expected a 400.');
        } catch (BadRequestException $exception) {
            $this->assertStringNotContainsString('<b>', $exception->getMessage());
        }
    }

    public function testIdAllocationSkipsExistingIdsIncludingIndexedOnes(): void
    {
        $root = $this->copyShare();
        file_put_contents($root . '/jobs/j-0042-escalate-x.md', "---\nid: j-0042\n---\n");
        file_put_contents($root . '/jobs/notes.txt', 'not a job');
        $index = json_decode((string)file_get_contents($root . '/index.json'), true);
        $index['jobs'][] = ['id' => 'j-0050', 'type' => 'job', 'kind' => 'apply', 'status' => 'done', 'target' => 'p-0001'];
        file_put_contents($root . '/index.json', json_encode($index));

        $result = $this->service($root)->create(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'hi']);

        $this->assertSame('j-0051', $result['id']);
        $this->assertFileExists($root . '/jobs/j-0051.md');
    }

    public function testIdsWidenPastFourDigits(): void
    {
        $root = $this->copyShare();
        file_put_contents($root . '/jobs/j-9999.md', "---\nid: j-9999\n---\n");

        $result = $this->service($root)->create(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'hi']);

        $this->assertSame('j-10000', $result['id']);
        $this->assertStringContainsString("prompt: q-10000\n", (string)file_get_contents($root . '/jobs/j-10000.md'));
    }

    /**
     * A sink where other writers have already taken the next few ids.
     *
     * @param int $taken How many create attempts report "already exists".
     */
    private function contendedSink(string $root, int $taken): ShareSink
    {
        return new class ($root, $taken) implements ShareSink {
            /**
             * @var list<string>
             */
            public array $attempted = [];
            private LocalShareSink $inner;

            public function __construct(string $root, private int $taken)
            {
                $this->inner = new LocalShareSink($root);
            }

            public function listJobs(): array
            {
                return $this->inner->listJobs();
            }

            public function createJob(string $name, string $contents): bool
            {
                $this->attempted[] = $name;
                if ($this->taken-- > 0) {
                    return false;
                }

                return $this->inner->createJob($name, $contents);
            }
        };
    }

    public function testCollisionMovesToTheNextId(): void
    {
        $root = $this->copyShare();
        $sink = $this->contendedSink($root, 4);

        $result = $this->service($root, $sink)->create(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'hi']);

        $this->assertSame('j-0008', $result['id']);
        $this->assertSame(['j-0004.md', 'j-0005.md', 'j-0006.md', 'j-0007.md', 'j-0008.md'], $sink->attempted);
        $this->assertSame(
            ['j-0001-thread-prompt.md', 'j-0003-escalate-facilitation.md', 'j-0008.md'],
            $this->jobFiles($root),
        );
        $this->assertStringContainsString("id: j-0008\n", (string)file_get_contents($root . '/jobs/j-0008.md'));
        $this->assertStringContainsString("prompt: q-0008\n", (string)file_get_contents($root . '/jobs/j-0008.md'));
    }

    public function testGivesUpAfterFiveCollisionsAndWritesNothing(): void
    {
        $root = $this->copyShare();
        $sink = $this->contendedSink($root, 99);

        try {
            $this->service($root, $sink)->create(['kind' => 'prompt', 'target' => 'th-0001', 'text' => 'hi']);
            $this->fail('Expected the share to be reported busy.');
        } catch (ShareUnavailableException) {
            $this->assertCount(5, $sink->attempted);
        }

        $this->assertCount(2, $this->jobFiles($root));
    }

    public function testLocalSinkNeverOverwrites(): void
    {
        $root = $this->copyShare();
        $sink = new LocalShareSink($root);

        $this->assertTrue($sink->createJob('j-0100.md', "first\n"));
        $this->assertFalse($sink->createJob('j-0100.md', "second\n"));

        $this->assertSame("first\n", file_get_contents($root . '/jobs/j-0100.md'));
    }

    public function testLocalSinkRefusesOtherNamesAndMissingJobsFolder(): void
    {
        $root = $this->copyShare();
        $sink = new LocalShareSink($root);

        foreach (['../x.md', 'j-1.md', 'j-0100.txt', 'tasks/j-0100.md'] as $name) {
            try {
                $sink->createJob($name, 'x');
                $this->fail('Expected a refusal for ' . $name);
            } catch (ShareUnavailableException) {
                $this->assertFileDoesNotExist($root . '/x.md');
            }
        }

        $this->expectException(ShareUnavailableException::class);
        new LocalShareSink($root . '/missing');
    }
}
