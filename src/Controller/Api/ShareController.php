<?php
declare(strict_types=1);

namespace App\Controller\Api;

use App\Share\ShareService;
use App\Share\ShareUnavailableException;
use Cake\Http\Exception\ServiceUnavailableException;
use Cake\Http\Response;

/**
 * Read-only proxy over the Nextcloud share.
 */
class ShareController extends AppController
{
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
}
