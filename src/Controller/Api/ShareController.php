<?php
declare(strict_types=1);

namespace App\Controller\Api;

use App\Share\ShareJobService;
use App\Share\ShareService;
use App\Share\ShareUnavailableException;
use Cake\Http\Exception\BadRequestException;
use Cake\Http\Exception\ServiceUnavailableException;
use Cake\Http\Response;

/**
 * Proxy over the Nextcloud share: reads the index and records, and queues jobs as new files in `jobs/`.
 */
class ShareController extends AppController
{
    /**
     * Return the share index.
     *
     * @return \Cake\Http\Response
     */
    public function index(): Response
    {
        $this->requireUserId();

        try {
            $index = ShareService::fromConfig()->index();
        } catch (ShareUnavailableException $exception) {
            throw new ServiceUnavailableException($exception->getMessage());
        }

        return $this->respond($index);
    }

    /**
     * Return one record with its body.
     *
     * @param string $id Record id.
     * @return \Cake\Http\Response
     */
    public function view(string $id): Response
    {
        $this->requireUserId();

        try {
            $record = ShareService::fromConfig()->record($id);
        } catch (ShareUnavailableException $exception) {
            throw new ServiceUnavailableException($exception->getMessage());
        }

        return $this->respond($record);
    }

    /**
     * Queue an owner action as a job file. The worker, not this app, carries it out.
     *
     * @return \Cake\Http\Response
     */
    public function createJob(): Response
    {
        $userId = $this->requireUserId();
        if (!str_starts_with(strtolower($this->request->getHeaderLine('Content-Type')), 'application/json')) {
            throw new BadRequestException('The body must be JSON.');
        }

        $limiter = $this->rateLimiter();
        $limiter->assertAvailable('share_job_account', (string)$userId);

        try {
            $job = ShareJobService::fromConfig()->create($this->request->getData());
        } catch (ShareUnavailableException $exception) {
            throw new ServiceUnavailableException($exception->getMessage());
        }
        $limiter->hit('share_job_account', (string)$userId);

        return $this->respond($job, [], 201);
    }
}
