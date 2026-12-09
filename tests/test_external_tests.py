import os
import shlex
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from pytest_mock import MockerFixture

import docker
from dcqc import tests
from dcqc.file import File
from dcqc.target import PairedTarget, SingleTarget
from dcqc.tests import (
    BaseTest,
    ExternalTestMixin,
    FastqcTest,
    FqLintTest,
    Kraken2QcTest,
    MatrixContentQcTest,
    Process,
    TestStatus,
)
from dcqc.tests.base_test import NOT_A_JSON_OBJECT_REASON
from dcqc.tests.constants import (
    FASTQC_CONTAINER,
    FQ_LINT_CONTAINER,
    KRAKEN2_QC_CONTAINER,
    MATRIX_CONTENT_QC_CONTAINER,
)


class TestExternalTestMixin:
    """Test the shared status and metrics logic of the external tests."""

    tmp_path: Path
    metrics_test: FqLintTest
    std_out_reason_test: ExternalTestMixin
    no_metrics_test: ExternalTestMixin

    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, tmp_path: Path, test_targets) -> None:
        self.tmp_path = tmp_path
        self.metrics_test = FqLintTest(test_targets["good_fastq"])
        self.std_out_reason_test = tests.OmeXmlSchemaTest(test_targets["good_tiff"])
        self.no_metrics_test = tests.LibTiffInfoTest(test_targets["good_tiff"])

    def write_outputs(
        self, std_out: str = "", std_err: str = "", exit_code: str = "0"
    ) -> dict[str, Path]:
        """Write the process output files, and return them by output name."""
        outputs = {
            "std_out": self.tmp_path / "std_out.txt",
            "std_err": self.tmp_path / "std_err.txt",
            "exit_code": self.tmp_path / "exit_code.txt",
        }
        outputs["std_out"].write_text(std_out)
        outputs["std_err"].write_text(std_err)
        outputs["exit_code"].write_text(exit_code)
        return outputs

    def test_that_all_external_tests_inherit_from_the_mixin_first(self):
        tests_list = BaseTest.list_subclasses()
        for test in tests_list:
            if issubclass(test, ExternalTestMixin):
                mro = test.__mro__
                mixin_index = mro.index(ExternalTestMixin)
                abc_index = mro.index(BaseTest)
                assert mixin_index < abc_index

    # _find_process_outputs

    def test_that_process_outputs_are_found_in_the_given_directory(self) -> None:
        # GIVEN the three output files in a directory
        expected_outputs = self.write_outputs()

        # WHEN the outputs are found in that directory
        outputs = ExternalTestMixin._find_process_outputs(self.tmp_path)

        # THEN each output name maps to its file in that directory
        assert outputs == expected_outputs

    @pytest.mark.parametrize(
        "missing_file", ["std_out.txt", "std_err.txt", "exit_code.txt"]
    )
    def test_for_an_error_when_a_process_output_file_is_missing(
        self, missing_file: str
    ) -> None:
        # GIVEN a directory with only two of the three output files
        self.write_outputs()
        (self.tmp_path / missing_file).unlink()

        # WHEN the outputs are found in that directory
        # THEN a FileNotFoundError names the missing file
        with pytest.raises(FileNotFoundError, match=missing_file):
            ExternalTestMixin._find_process_outputs(self.tmp_path)

    def test_that_process_outputs_are_found_in_the_current_directory_by_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # GIVEN the three output files in the current directory
        self.write_outputs()
        monkeypatch.chdir(self.tmp_path)

        # WHEN the outputs are found with no search directory
        outputs = ExternalTestMixin._find_process_outputs()

        # THEN each output name maps to its file in the current directory
        assert outputs == {
            "std_out": Path("std_out.txt"),
            "std_err": Path("std_err.txt"),
            "exit_code": Path("exit_code.txt"),
        }

    # _interpret_process_outputs

    @pytest.mark.parametrize(
        "test_name, exit_code, expected_status, expected_reason",
        [
            # The pass code gives no reason
            ("metrics_test", "0", TestStatus.PASS, ""),
            # The whitespace around the exit code is removed
            ("metrics_test", "1\n", TestStatus.FAIL, "err"),
            # The fail code gives the reason from failure_reason_location
            ("metrics_test", "1", TestStatus.FAIL, "err"),
            ("std_out_reason_test", "1", TestStatus.FAIL, "out"),
            # Any other code gives an error, with the reason always from stderr
            ("std_out_reason_test", "2", TestStatus.ERROR, "err"),
        ],
    )
    def test_that_the_exit_code_gives_the_status_and_the_reason(
        self,
        test_name: str,
        exit_code: str,
        expected_status: TestStatus,
        expected_reason: str,
    ) -> None:
        # GIVEN outputs with text on stdout and stderr, and an exit code
        test: ExternalTestMixin = getattr(self, test_name)
        outputs = self.write_outputs("out", "err", exit_code)

        # WHEN the outputs are interpreted
        status = test._interpret_process_outputs(outputs)

        # THEN the status and the reason come from the exit code
        assert status == expected_status
        assert test.status_reason == expected_reason

    def test_for_an_error_when_the_exit_code_is_not_an_integer(self) -> None:
        # GIVEN an exit code that is not an integer
        outputs = self.write_outputs(exit_code="not a code")

        # WHEN the outputs are interpreted
        # THEN a ValueError is raised
        with pytest.raises(ValueError):
            self.metrics_test._interpret_process_outputs(outputs)

    # _read_json_metrics

    @pytest.mark.parametrize(
        "status", [TestStatus.ERROR, TestStatus.NONE, TestStatus.SKIP]
    )
    def test_that_metrics_are_not_read_unless_the_test_passed_or_failed(
        self, status: TestStatus
    ) -> None:
        # GIVEN stdout that is not a JSON object
        outputs = self.write_outputs("not json", "err")

        # WHEN the metrics are read for a status that is not pass or fail
        result = self.metrics_test._read_json_metrics(outputs, status, "key")

        # THEN stdout is not read, and the status does not change
        assert result == status
        assert self.metrics_test.metrics == {}
        assert self.metrics_test.status_reason == ""

    @pytest.mark.parametrize("status", [TestStatus.PASS, TestStatus.FAIL])
    @pytest.mark.parametrize("std_out", ["", " \n", "{}"])
    def test_that_empty_std_out_or_an_empty_json_object_gives_no_metrics(
        self, status: TestStatus, std_out: str
    ) -> None:
        # GIVEN stdout that is empty, holds only whitespace, or holds an
        # empty JSON object
        outputs = self.write_outputs(std_out)

        # WHEN the metrics are read
        result = self.metrics_test._read_json_metrics(outputs, status, "key")

        # THEN there are no metrics, and the status does not change
        assert result == status
        assert self.metrics_test.metrics == {}

    @pytest.mark.parametrize("status", [TestStatus.PASS, TestStatus.FAIL])
    def test_that_a_json_object_is_saved_under_the_key(
        self, status: TestStatus
    ) -> None:
        # GIVEN stdout that holds a JSON object, and a reason from a fail
        outputs = self.write_outputs('{"records": 4, "files": ["a.fastq"]}\n')
        self.metrics_test.status_reason = "earlier reason"

        # WHEN the metrics are read
        result = self.metrics_test._read_json_metrics(outputs, status, "key")

        # THEN the object is saved under the key, and the status and the
        # reason do not change
        assert result == status
        assert self.metrics_test.metrics == {
            "key": {"records": 4, "files": ["a.fastq"]}
        }
        assert self.metrics_test.status_reason == "earlier reason"

    @pytest.mark.parametrize("status", [TestStatus.PASS, TestStatus.FAIL])
    @pytest.mark.parametrize(
        "std_err, expected_reason",
        [
            # The reason holds the stderr text after the fixed message
            ("err", f"{NOT_A_JSON_OBJECT_REASON}\nerr"),
            # Empty stderr gives only the fixed message
            ("", NOT_A_JSON_OBJECT_REASON),
        ],
    )
    @pytest.mark.parametrize("std_out", ["not json", "{", "[]", '"x"', "5", "null"])
    def test_that_std_out_that_is_not_a_json_object_gives_an_error(
        self, status: TestStatus, std_err: str, expected_reason: str, std_out: str
    ) -> None:
        # GIVEN stdout that is not one JSON object
        outputs = self.write_outputs(std_out, std_err)

        # WHEN the metrics are read for a test that passed or failed
        result = self.metrics_test._read_json_metrics(outputs, status, "key")

        # THEN the status is error, the reason holds the fixed message and
        # any stderr text, and there are no metrics
        assert result == TestStatus.ERROR
        assert self.metrics_test.status_reason == expected_reason
        assert self.metrics_test.metrics == {}

    # compute_status

    def test_that_compute_status_does_not_generate_the_process(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN the outputs of a process that ran, and a spy on
        # generate_process, which would stage the files of the target
        outputs = self.write_outputs('{"records": 4}', "", "0")
        mocker.patch.object(
            self.metrics_test, "_find_process_outputs", return_value=outputs
        )
        generate_process = mocker.spy(self.metrics_test, "generate_process")

        # WHEN the status is computed
        status = self.metrics_test.compute_status()

        # THEN the status comes only from the output files, and the process
        # is not generated
        assert status == TestStatus.PASS
        generate_process.assert_not_called()

    def test_that_std_out_is_not_read_when_metrics_key_is_not_set(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a test with no metrics_key, the pass code, and stdout that is
        # not a JSON object
        outputs = self.write_outputs("not json", "", "0")
        mocker.patch.object(
            self.no_metrics_test, "_find_process_outputs", return_value=outputs
        )
        read_json_metrics = mocker.spy(self.no_metrics_test, "_read_json_metrics")

        # WHEN the status is computed
        status = self.no_metrics_test.compute_status()

        # THEN the test passes, and the metrics are not read
        assert status == TestStatus.PASS
        assert self.no_metrics_test.metrics == {}
        read_json_metrics.assert_not_called()

    def test_that_compute_status_saves_metrics_under_the_metrics_key(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a test with a metrics_key, the fail code, and a JSON object
        outputs = self.write_outputs('{"records": 4}', "lint problem", "1")
        mocker.patch.object(
            self.metrics_test, "_find_process_outputs", return_value=outputs
        )

        # WHEN the status is computed
        status = self.metrics_test.compute_status()

        # THEN the test fails with the stderr reason, and the object is saved
        # under the metrics_key of the class
        assert status == TestStatus.FAIL
        assert self.metrics_test.status_reason == "lint problem"
        assert self.metrics_test.metrics == {"fq_lint": {"records": 4}}

    def test_that_compute_status_keeps_the_reason_of_an_error_exit_code(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a test with a metrics_key, an error code, and partial stdout
        outputs = self.write_outputs('{"rec', "tool crashed", "2")
        mocker.patch.object(
            self.metrics_test, "_find_process_outputs", return_value=outputs
        )

        # WHEN the status is computed
        status = self.metrics_test.compute_status()

        # THEN the status is error, the reason is the stderr text only, and
        # there are no metrics
        assert status == TestStatus.ERROR
        assert self.metrics_test.status_reason == "tool crashed"
        assert self.metrics_test.metrics == {}


def test_that_a_process_can_be_serialized_and_deserialized():
    process = Process("foo:bar", ["python"])
    process_dict = process.to_dict()
    process_from_dict = Process.from_dict(process_dict)
    assert process_dict == process_from_dict.to_dict()


# TODO Make changes to fully support Docker-enabled tests in macOS once it is possile
def docker_enabled_test(func):
    """Marks Docker-enabled tests to only run in Linux environments."""
    return pytest.mark.skipif(
        "linux" not in sys.platform.lower(),
        reason="Docker-enabled tests only run in Linux",
    )(func)


class DockerExecutor:
    """Class for executing a command in a docker container."""

    def __init__(self, image: str, command: str, file_path: str):
        """Initialize the class."""
        self.image = image
        self.command = self.format_command_for_sh(command)
        self.local_path = file_path
        self.container_path = os.path.join("/", file_path.split("/")[-1])

    def format_command_for_sh(self, command):
        """Format the command for sh -c.
        Standardizes command execution across containers."""
        escaped_command = shlex.quote(command)
        formatted_command = f"sh -c {escaped_command}"
        return formatted_command

    def execute(self):
        """Execute the command in a docker container."""
        client = docker.from_env()
        container = client.containers.run(
            image=self.image,
            command=self.command,
            detach=True,
            stdout=True,
            stderr=True,
            volumes={self.local_path: {"bind": self.container_path, "mode": "ro"}},
            working_dir="/",
        )
        self.exit_code = str(container.wait()["StatusCode"])
        self.std_out = container.logs(stdout=True, stderr=False).decode("utf-8")
        self.std_err = container.logs(stdout=False, stderr=True).decode("utf-8")


class MultiFileDockerExecutor(DockerExecutor):
    """Run a command in a container with each file bind-mounted read-only.

    DockerExecutor mounts one file. This class mounts each file in
    MOUNT_DIR, which is also the working directory, so a command can get
    all the files of a PairedTarget by their names. A separate directory
    keeps the mounts from hiding a directory of the image, such as /app.
    """

    MOUNT_DIR = "/data"

    def __init__(self, image: str, command: str, file_paths: list[str]) -> None:
        """Initialize the class.

        Raises:
            ValueError: If two file paths have the same file name, because
                they would get the same mount point in the container.
        """
        super().__init__(image, command, file_paths[0])
        names = [os.path.basename(path) for path in file_paths]
        if len(set(names)) != len(names):
            message = f"The file paths do not have unique file names: {file_paths}"
            raise ValueError(message)
        self.file_paths = file_paths

    def execute(self) -> None:
        """Execute the command in a docker container."""
        volumes = {
            path: {
                "bind": f"{self.MOUNT_DIR}/{os.path.basename(path)}",
                "mode": "ro",
            }
            for path in self.file_paths
        }
        client = docker.from_env()
        container = client.containers.run(
            image=self.image,
            command=self.command,
            detach=True,
            stdout=True,
            stderr=True,
            volumes=volumes,
            working_dir=self.MOUNT_DIR,
        )
        try:
            self.exit_code = str(container.wait()["StatusCode"])
            self.std_out = container.logs(stdout=True, stderr=False).decode("utf-8")
            self.std_err = container.logs(stdout=False, stderr=True).decode("utf-8")
        finally:
            container.remove(force=True)


class TestLibTiffInfoTest:
    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, test_targets):
        self.good_tiff_target = test_targets["good_tiff"]
        self.good_tiff_test = tests.LibTiffInfoTest(self.good_tiff_target)
        self.bad_tiff_target = test_targets["wrong_file_type_and_md5_txt"]
        self.bad_tiff_test = tests.LibTiffInfoTest(self.bad_tiff_target)

    def test_that_the_libtiff_info_test_command_is_produced(self):
        process = self.good_tiff_test.generate_process()
        assert "tiffinfo" in process.command

    @docker_enabled_test
    def test_that_the_libtiff_info_test_exit_code_is_0_when_it_should_be(self):
        # 0 is pass
        process = self.good_tiff_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_tiff_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "0"

    @docker_enabled_test
    def test_that_the_libtiff_info_test_exit_code_is_1_when_it_should_be(self):
        # 1 is fail
        process = self.bad_tiff_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.bad_tiff_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "1"

    def test_that_the_libtiff_info_test_correctly_interprets_exit_code_0_and_1(
        self, mocker
    ):
        # 0 is pass, 1 is fail
        with TemporaryDirectory() as tmp_dir:
            path_0 = Path(tmp_dir, "code_0.txt")
            path_1 = Path(tmp_dir, "code_1.txt")
            path_0.write_text("0")
            path_1.write_text("1")
            pass_outputs = {"std_out": path_1, "std_err": path_1, "exit_code": path_0}
            fail_outputs = {"std_out": path_0, "std_err": path_0, "exit_code": path_1}

            test = tests.LibTiffInfoTest(self.good_tiff_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=pass_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.PASS

            test = tests.LibTiffInfoTest(self.bad_tiff_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=fail_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.FAIL


class TestBioFormatsInfoTest:
    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, test_targets):
        self.good_ome_tiff_target = test_targets["good_ome_tiff"]
        self.good_ome_tiff_test = tests.BioFormatsInfoTest(self.good_ome_tiff_target)
        self.good_txt_target = test_targets["good_txt"]
        self.good_txt_test = tests.BioFormatsInfoTest(self.good_txt_target)

    def test_that_the_bioformats_info_test_command_is_produced(self):
        process = self.good_ome_tiff_test.generate_process()
        assert "showinf" in process.command

    @docker_enabled_test
    def test_that_the_bioformats_info_test_exit_code_is_0_when_it_should_be(self):
        # 0 is pass
        process = self.good_ome_tiff_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_ome_tiff_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "0"

    @docker_enabled_test
    def test_that_the_bioformats_info_test_exit_code_is_1_when_it_should_be(self):
        # 1 is fail
        process = self.good_txt_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_txt_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "1"

    def test_that_the_bioformats_info_test_correctly_interprets_exit_code_0_and_1(
        self, mocker
    ):
        # 0 is pass, 1 is fail
        with TemporaryDirectory() as tmp_dir:
            path_0 = Path(tmp_dir, "code_0.txt")
            path_1 = Path(tmp_dir, "code_1.txt")
            path_0.write_text("0")
            path_1.write_text("1")
            pass_outputs = {"std_out": path_1, "std_err": path_1, "exit_code": path_0}
            fail_outputs = {"std_out": path_0, "std_err": path_0, "exit_code": path_1}

            test = tests.BioFormatsInfoTest(self.good_ome_tiff_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=pass_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.PASS

            test = tests.BioFormatsInfoTest(self.good_txt_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=fail_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.FAIL


class TestOmeXmlSchemaTest:
    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, test_targets):
        self.good_ome_tiff_target = test_targets["good_ome_tiff"]
        self.good_ome_tiff_test = tests.OmeXmlSchemaTest(self.good_ome_tiff_target)
        self.good_txt_target = test_targets["good_txt"]
        self.good_txt_test = tests.OmeXmlSchemaTest(self.good_txt_target)

    def test_that_the_ome_xml_schema_test_command_is_produced(self):
        process = self.good_ome_tiff_test.generate_process()
        assert "xmlvalid" in process.command

    @docker_enabled_test
    def test_that_the_ome_xml_schema_test_exit_code_is_0_when_it_should_be(self):
        # 0 is pass
        process = self.good_ome_tiff_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_ome_tiff_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "0"

    @docker_enabled_test
    def test_that_the_ome_xml_schema_test_exit_code_is_1_when_it_should_be(self):
        # 1 is fail
        process = self.good_txt_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_txt_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "1"

    def test_that_the_ome_xml_info_test_correctly_interprets_exit_code_0_and_1(
        self, mocker
    ):
        # 0 is pass, 1 is fail
        with TemporaryDirectory() as tmp_dir:
            path_0 = Path(tmp_dir, "code_0.txt")
            path_1 = Path(tmp_dir, "code_1.txt")
            path_0.write_text("0")
            path_1.write_text("1")
            pass_outputs = {"std_out": path_1, "std_err": path_1, "exit_code": path_0}
            fail_outputs = {"std_out": path_0, "std_err": path_0, "exit_code": path_1}

            test = tests.OmeXmlSchemaTest(self.good_ome_tiff_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=pass_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.PASS

            test = tests.OmeXmlSchemaTest(self.good_txt_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=fail_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.FAIL


class TestGrepDateTest:
    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, test_targets):
        self.good_txt_target = test_targets["good_txt"]
        self.good_txt_test = tests.GrepDateTest(self.good_txt_target)
        self.bad_txt_target = test_targets["date_string_txt"]
        self.bad_txt_test = tests.GrepDateTest(self.bad_txt_target)

    def test_that_the_grep_date_test_command_is_produced(self):
        process = self.good_txt_test.generate_process()
        assert "grep" in process.command

    @docker_enabled_test
    def test_that_the_grep_date_test_exit_code_is_0_when_it_should_be(self):
        # 0 is fail
        process = self.bad_txt_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.bad_txt_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "0"

    @docker_enabled_test
    def test_that_the_grep_date_test_exit_code_is_1_when_it_should_be(self):
        # 1 is pass
        process = self.good_txt_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_txt_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "1"

    def test_that_the_grep_date_test_correctly_interprets_exit_code_0_and_1(
        self, mocker
    ):
        # 1 is pass, 0 is fail
        with TemporaryDirectory() as tmp_dir:
            path_0 = Path(tmp_dir, "code_0.txt")
            path_1 = Path(tmp_dir, "code_1.txt")
            path_0.write_text("0")
            path_1.write_text("1")
            fail_outputs = {"std_out": path_1, "std_err": path_1, "exit_code": path_0}
            pass_outputs = {"std_out": path_0, "std_err": path_0, "exit_code": path_1}

            test = tests.GrepDateTest(self.good_txt_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=pass_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.PASS

            test = tests.GrepDateTest(self.bad_txt_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=fail_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.FAIL


class TestTiffTag306DateTimeTest:
    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, test_targets):
        self.good_tiff_target = test_targets["good_tiff"]
        self.good_tiff_test = tests.TiffTag306DateTimeTest(self.good_tiff_target)
        self.bad_tiff_target = test_targets["dirty_datetime_in_tag_tiff"]
        self.bad_tiff_test = tests.TiffTag306DateTimeTest(self.bad_tiff_target)

    def test_that_the_tifftag306datetimetest_command_is_produced(self):
        process = self.good_tiff_test.generate_process()
        assert "jq" in process.command

    @docker_enabled_test
    def test_that_the_tifftag306datetimetest_exit_code_is_1_when_it_should_be(self):
        # 1 is pass
        process = self.good_tiff_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_tiff_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "1"

    @docker_enabled_test
    def test_that_the_tifftag306datetimetest_exit_code_is_0_when_it_should_be(self):
        process = self.bad_tiff_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.bad_tiff_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "0"

    def test_that_the_tifftag306datetimetest_correctly_interprets_exit_code_0_and_1(
        self, mocker
    ):
        # 1 is pass, 0 is fail
        with TemporaryDirectory() as tmp_dir:
            path_0 = Path(tmp_dir, "code_0.txt")
            path_1 = Path(tmp_dir, "code_1.txt")
            path_0.write_text("0")
            path_1.write_text("1")
            fail_outputs = {"std_out": path_1, "std_err": path_1, "exit_code": path_0}
            pass_outputs = {"std_out": path_0, "std_err": path_0, "exit_code": path_1}

            test = tests.TiffTag306DateTimeTest(self.good_tiff_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=pass_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.PASS

            test = tests.TiffTag306DateTimeTest(self.bad_tiff_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=fail_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.FAIL


class TestTiffDateTimeTest:
    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, test_targets):
        self.good_tiff_target = test_targets["good_tiff"]
        self.good_tiff_test = tests.TiffDateTimeTest(self.good_tiff_target)
        self.bad_tiff_target = test_targets["date_in_tag_tiff"]
        self.bad_tiff_test = tests.TiffDateTimeTest(self.bad_tiff_target)

    def test_that_the_tiffdatetimetest_command_is_produced(self):
        process = self.good_tiff_test.generate_process()
        assert "grep" in process.command

    @docker_enabled_test
    def test_that_the_tiffdatetimetest_exit_code_is_0_when_it_should_be(self):
        process = self.bad_tiff_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.bad_tiff_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "0"

    @docker_enabled_test
    def test_that_the_tiffdatetimetest_exit_code_is_1_when_it_should_be(self):
        process = self.good_tiff_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_tiff_target.file.url
        )
        executor.execute()
        assert executor.exit_code == "1"

    def test_that_the_tiffdatetimetest_correctly_interprets_exit_code_0_and_1(
        self, mocker
    ):
        # 1 is pass, 0 is fail
        with TemporaryDirectory() as tmp_dir:
            path_0 = Path(tmp_dir, "code_0.txt")
            path_1 = Path(tmp_dir, "code_1.txt")
            path_0.write_text("0")
            path_1.write_text("1")
            fail_outputs = {"std_out": path_1, "std_err": path_1, "exit_code": path_0}
            pass_outputs = {"std_out": path_0, "std_err": path_0, "exit_code": path_1}

            test = tests.TiffDateTimeTest(self.good_tiff_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=pass_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.PASS

            test = tests.TiffDateTimeTest(self.bad_tiff_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=fail_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.FAIL


class TestH5adHtanValidatorTest:
    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, test_targets):
        self.good_h5ad_target = test_targets["htan_good_h5ad"]
        self.good_h5ad_test = tests.H5adHtanValidatorTest(self.good_h5ad_target)
        self.bad_h5ad_target = test_targets["htan_bad_h5ad"]
        self.bad_h5ad_test = tests.H5adHtanValidatorTest(self.bad_h5ad_target)
        self.txt_target = test_targets["good_txt"]
        self.txt_test = tests.H5adHtanValidatorTest(self.txt_target)

    def test_that_the_command_is_produced(self):
        process = self.good_h5ad_test.generate_process()
        assert "/usr/local/bin/h5ad.py" in process.command

    @docker_enabled_test
    def test_that_the_exit_code_is_1_when_it_should_be(self):
        process = self.bad_h5ad_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.bad_h5ad_target.file.url
        )
        executor.execute()
        assert "File:  htan_bad.h5ad" in executor.std_out
        assert "Cellxgene run has errors. " in executor.std_out
        assert "HTAN Validation Failed." in executor.std_out
        assert "'cellxgene-schema output: Starting validation" in executor.std_out
        assert "HTAN-specific Validation Errors:" in executor.std_out
        assert executor.exit_code == "1"

    @docker_enabled_test
    def test_that_the_exit_code_is_0_when_it_should_be(self):
        process = self.good_h5ad_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.good_h5ad_target.file.url
        )
        executor.execute()
        assert "File:  htan_good.h5ad" in executor.std_out
        assert "Cellxgene run successful." in executor.std_out
        assert "Validation Passed!" in executor.std_out
        assert executor.exit_code == "0"

    @docker_enabled_test
    def test_that_wrong_file_type_has_1_exit_code(self):
        process = self.txt_test.generate_process()
        executor = DockerExecutor(
            process.container, process.command, self.txt_target.file.url
        )
        executor.execute()
        print(executor.std_out)
        assert executor.std_out == (
            "HTAN h5ad File Validator\n"
            "File:  test.txt\n"
            "An error occurred while trying to open test.txt\n"
            "Unable to synchronously open file (file signature not found)\n"
            "\n"
        )
        assert executor.exit_code == "1"

    def test_that_the_test_correctly_interprets_exit_code_0_and_1(self, mocker):
        # 1 is pass, 0 is fail
        with TemporaryDirectory() as tmp_dir:
            path_0 = Path(tmp_dir, "code_0.txt")
            path_1 = Path(tmp_dir, "code_1.txt")
            path_0.write_text("0")
            path_1.write_text("1")
            fail_outputs = {"std_out": path_1, "std_err": path_1, "exit_code": path_0}
            pass_outputs = {"std_out": path_0, "std_err": path_0, "exit_code": path_1}

            test = tests.TiffDateTimeTest(self.good_h5ad_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=pass_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.PASS

            test = tests.TiffDateTimeTest(self.bad_h5ad_target)
            mocker.patch.object(
                test, "_find_process_outputs", return_value=fail_outputs
            )
            test_status = test.get_status()
            assert test_status == TestStatus.FAIL


FASTQ_METADATA: dict[str, str] = {"file_type": "fastq"}
MATRIX_METADATA: dict[str, str] = {"file_type": "CELLRANGER-MATRIX"}


class TestFastqProcesses:
    """Check the processes of the FASTQ and matrix tests without Docker.

    These tests only make a Process, so they do not need the images. They
    are not in the FastqContainerTests subclasses, because those skip when
    the image is not present, and CI does not pull the images.
    """

    @pytest.mark.parametrize(
        ("test_cls", "container", "data_path", "metadata"),
        [
            (
                FastqcTest,
                FASTQC_CONTAINER,
                "test_fastq_files/good_R1.fastq",
                FASTQ_METADATA,
            ),
            (
                FqLintTest,
                FQ_LINT_CONTAINER,
                "test_fastq_files/good_R1.fastq",
                FASTQ_METADATA,
            ),
            (
                Kraken2QcTest,
                KRAKEN2_QC_CONTAINER,
                "test_fastq_files/good_R1.fastq",
                FASTQ_METADATA,
            ),
            (
                MatrixContentQcTest,
                MATRIX_CONTENT_QC_CONTAINER,
                "test_cellranger_files/good.tar.gz",
                MATRIX_METADATA,
            ),
        ],
    )
    def test_that_the_command_is_produced_for_a_single_target(
        self,
        test_cls: type[ExternalTestMixin],
        container: str,
        data_path: str,
        metadata: dict[str, str],
        get_data: Callable[[str], Path],
    ) -> None:
        # GIVEN a test with one file
        path = get_data(data_path)
        test = test_cls(SingleTarget([File(path.as_posix(), metadata)]))
        # WHEN I generate the process
        process = test.generate_process()
        # THEN the process uses the image of the test
        assert process.container == container
        # AND the command runs the entry file on the quoted file name only
        assert process.command == f"python3 /app/run.py {shlex.quote(path.name)}"

    @pytest.mark.parametrize("test_cls", [FastqcTest, FqLintTest, Kraken2QcTest])
    def test_that_the_command_has_both_files_of_a_paired_target_in_order(
        self,
        test_cls: type[ExternalTestMixin],
        get_data: Callable[[str], Path],
    ) -> None:
        # GIVEN a test with a pair of FASTQ files
        files = [
            File(get_data(f"test_fastq_files/{name}").as_posix(), FASTQ_METADATA)
            for name in ("good_R1.fastq", "good_R2.fastq")
        ]
        test = test_cls(PairedTarget(files))
        # WHEN I generate the process
        process = test.generate_process()
        # THEN the command has both file names, in the order of the target
        assert process.command == "python3 /app/run.py good_R1.fastq good_R2.fastq"

    @pytest.mark.parametrize(
        "test_cls", [FastqcTest, FqLintTest, Kraken2QcTest, MatrixContentQcTest]
    )
    def test_that_a_file_name_with_a_quote_cannot_run_shell_code(
        self, test_cls: type[ExternalTestMixin], tmp_path: Path
    ) -> None:
        # GIVEN a file whose name holds a single quote and shell code
        name = "x';id;'.fastq"
        path = tmp_path / name
        path.touch()
        test = test_cls(SingleTarget([File(path.as_posix(), FASTQ_METADATA)]))
        # WHEN I generate the process
        process = test.generate_process()
        # THEN the shell gets the file name back as one argument
        assert shlex.split(process.command) == ["python3", "/app/run.py", name]

    def test_that_the_kraken2_qc_test_process_asks_for_enough_resources(
        self, test_targets: dict[str, SingleTarget]
    ) -> None:
        # GIVEN a Kraken2 test with one FASTQ file
        test = Kraken2QcTest(test_targets["good_fastq"])
        # WHEN I generate the process
        process = test.generate_process()
        # THEN the process asks for enough resources to load the database
        assert process.cpus == 4
        assert process.memory == 16


class FastqContainerTests:
    """Shared helpers to run a FASTQ test in its real container.

    A subclass sets container to the image of its test. Each test skips
    when the image is not present locally, so pull the image first, for
    example docker pull FASTQC_CONTAINER.

    The FASTQ files come from tests/data/test_fastq_files. See the README
    there for each file.
    """

    container: str
    tmp_path: Path
    get_data: Callable[[str], Path]

    @pytest.fixture(scope="function", autouse=True)
    def setup_method(self, tmp_path: Path, get_data: Callable[[str], Path]) -> None:
        try:
            docker.from_env().images.get(self.container)
        except docker.errors.DockerException:
            pytest.skip(
                f"Docker is not available or image {self.container} is not present"
            )
        self.tmp_path = tmp_path
        self.get_data = get_data

    def get_fastq(self, filename: str) -> tuple[Path, File]:
        """Get the path and the File of a sample in test_fastq_files."""
        path = self.get_data(f"test_fastq_files/{filename}")
        return path, File(path.as_posix(), FASTQ_METADATA)

    def run_test(
        self, test: ExternalTestMixin, file_paths: list[Path], mocker: MockerFixture
    ) -> TestStatus:
        """Run the process of the test in Docker, and get the test status."""
        process = test.generate_process()
        executor = MultiFileDockerExecutor(
            process.container, process.command, [str(path) for path in file_paths]
        )
        executor.execute()
        output_dir = self.tmp_path / "outputs"
        output_dir.mkdir()
        outputs = {
            "std_out": output_dir / "std_out.txt",
            "std_err": output_dir / "std_err.txt",
            "exit_code": output_dir / "exit_code.txt",
        }
        outputs["std_out"].write_text(executor.std_out)
        outputs["std_err"].write_text(executor.std_err)
        outputs["exit_code"].write_text(executor.exit_code)
        mocker.patch.object(test, "_find_process_outputs", return_value=outputs)
        return test.get_status()


@docker_enabled_test
class TestFastqcTest(FastqContainerTests):
    """Run FastqcTest in its real container, and interpret the real outputs.

    The older FASTQ fixtures in tests/data (fastq1.fastq, fastq2.fastq.gz)
    are not valid FASTQ for FastQC.
    """

    container = FASTQC_CONTAINER

    def test_that_a_good_fastq_file_passes(self, mocker: MockerFixture) -> None:
        # GIVEN a FastQC test with one valid FASTQ file
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        test = FastqcTest(SingleTarget([r1_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [r1_path], mocker)
        # THEN the test passes
        assert status == TestStatus.PASS
        # AND the metrics show that every module passed
        files = test.metrics["fastqc"]["files"]
        assert len(files) == 1
        assert files[0]["fname"] == "good_R1.fastq"
        assert files[0]["total_sequences"] == 1000
        modules = files[0]["modules"]
        assert modules
        assert set(modules.values()) == {"PASS"}

    def test_that_a_good_compressed_fastq_file_passes(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a FastQC test with one valid gzipped FASTQ file
        gz_path, gz_file = self.get_fastq("good_R1.fastq.gz")
        test = FastqcTest(SingleTarget([gz_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [gz_path], mocker)
        # THEN the test passes, and FastQC read every read in the file
        assert status == TestStatus.PASS
        files = test.metrics["fastqc"]["files"]
        assert files[0]["fname"] == "good_R1.fastq.gz"
        assert files[0]["total_sequences"] == 1000

    def test_that_a_good_fastq_pair_passes_and_compares_the_read_counts(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a FastQC test with a pair of valid FASTQ files
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        r2_path, r2_file = self.get_fastq("good_R2.fastq")
        test = FastqcTest(PairedTarget([r1_file, r2_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [r1_path, r2_path], mocker)
        # THEN the test passes
        assert status == TestStatus.PASS
        # AND the metrics hold each file and the read counts of the pair
        metrics = test.metrics["fastqc"]
        fnames = [file["fname"] for file in metrics["files"]]
        assert fnames == ["good_R1.fastq", "good_R2.fastq"]
        parity = metrics["aggregate"]["paired_fastq_parity"]
        assert "good_R1.fastq=1000" in parity
        assert "good_R2.fastq=1000" in parity
        assert "error" not in metrics["multiqc"]

    def test_that_a_pair_with_different_read_counts_passes_and_reports_them(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a FastQC test with a pair of valid FASTQ files whose read
        # counts are different
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        r2_path, r2_file = self.get_fastq("fewer_reads_R2.fastq")
        test = FastqcTest(PairedTarget([r1_file, r2_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [r1_path, r2_path], mocker)
        # THEN the test passes, because the comparison gives only information
        # (PairedFastqParityTest is the test that fails this pair)
        assert status == TestStatus.PASS
        # AND the metrics hold the two different read counts
        metrics = test.metrics["fastqc"]
        counts = [file["total_sequences"] for file in metrics["files"]]
        assert counts == [1000, 500]
        parity = metrics["aggregate"]["paired_fastq_parity"]
        assert "good_R1.fastq=1000" in parity
        assert "fewer_reads_R2.fastq=500" in parity

    def test_that_a_fastq_file_with_a_failed_module_fails(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a FastQC test with a FASTQ file of identical poly-A reads
        path, file = self.get_fastq("failed_modules.fastq")
        test = FastqcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test fails, and the reason names the failed modules
        assert status == TestStatus.FAIL
        assert "FastQC FAIL module(s)" in test.status_reason
        # AND the metrics show the failed modules
        modules = test.metrics["fastqc"]["files"][0]["modules"]
        assert modules["Per base sequence content"] == "FAIL"

    def test_that_a_file_that_is_not_fastq_fails(
        self, test_targets: dict[str, SingleTarget], mocker: MockerFixture
    ) -> None:
        # GIVEN a FastQC test with a text file
        target = test_targets["good_txt"]
        test = FastqcTest(target)
        # WHEN I run the test in its container
        status = self.run_test(test, [Path(target.file.url)], mocker)
        # THEN the test fails, because FastQC could not process the file
        assert status == TestStatus.FAIL
        assert "FastQC could not process the file" in test.status_reason
        # AND the metrics hold the error for the file
        files = test.metrics["fastqc"]["files"]
        assert files[0]["fname"] == "test.txt"
        assert "error" in files[0]

    def test_that_a_file_that_is_missing_in_the_container_is_an_error(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a FastQC test with a pair of FASTQ files
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        _, r2_file = self.get_fastq("good_R2.fastq")
        test = FastqcTest(PairedTarget([r1_file, r2_file]))
        # WHEN I run the test in its container with only the first file
        status = self.run_test(test, [r1_path], mocker)
        # THEN the status is error, not failed, and there are no metrics
        assert status == TestStatus.ERROR
        assert "good_R2.fastq" in test.status_reason
        assert test.metrics == {}


@docker_enabled_test
class TestFqLintTest(FastqContainerTests):
    """Run FqLintTest in its real container, and interpret the real outputs.

    fq lint checks only the structure of each read, so failed_modules.fastq
    (which FastQC fails) passes here. The old fixture fastq1.fastq holds
    only line numbers, so it is the sample of a FASTQ file that is not
    valid.
    """

    container = FQ_LINT_CONTAINER

    def test_that_a_good_fastq_file_passes(self, mocker: MockerFixture) -> None:
        # GIVEN an fq lint test with one valid FASTQ file
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        test = FqLintTest(SingleTarget([r1_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [r1_path], mocker)
        # THEN the test passes
        assert status == TestStatus.PASS
        # AND the metrics show that fq lint read every read with no errors
        files = test.metrics["fq_lint"]["files"]
        assert files == [
            {
                "fname": "good_R1.fastq",
                "status": "pass",
                "records": 1000,
                "n_errors": 0,
                "n_warnings": 0,
                "errors": [],
            }
        ]

    def test_that_a_good_compressed_fastq_file_passes(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN an fq lint test with one valid gzipped FASTQ file
        gz_path, gz_file = self.get_fastq("good_R1.fastq.gz")
        test = FqLintTest(SingleTarget([gz_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [gz_path], mocker)
        # THEN the test passes, and fq lint read every read in the file
        assert status == TestStatus.PASS
        files = test.metrics["fq_lint"]["files"]
        assert files[0]["fname"] == "good_R1.fastq.gz"
        assert files[0]["records"] == 1000

    def test_that_a_good_fastq_pair_passes(self, mocker: MockerFixture) -> None:
        # GIVEN an fq lint test with a pair of valid FASTQ files
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        r2_path, r2_file = self.get_fastq("good_R2.fastq")
        test = FqLintTest(PairedTarget([r1_file, r2_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [r1_path, r2_path], mocker)
        # THEN the test passes, and the metrics hold each file
        assert status == TestStatus.PASS
        files = test.metrics["fq_lint"]["files"]
        assert [file["fname"] for file in files] == ["good_R1.fastq", "good_R2.fastq"]
        assert [file["status"] for file in files] == ["pass", "pass"]

    def test_that_a_file_with_a_failed_fastqc_module_passes(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN an fq lint test with a FASTQ file of identical poly-A reads
        path, file = self.get_fastq("failed_modules.fastq")
        test = FqLintTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test passes, because the structure of each read is valid
        assert status == TestStatus.PASS

    def test_that_a_fastq_file_that_is_not_valid_fails(
        self, get_data: Callable[[str], Path], mocker: MockerFixture
    ) -> None:
        # GIVEN an fq lint test with a pair, where the second file is not
        # valid FASTQ
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        bad_path = get_data("fastq1.fastq")
        bad_file = File(bad_path.as_posix(), FASTQ_METADATA)
        test = FqLintTest(PairedTarget([r1_file, bad_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [r1_path, bad_path], mocker)
        # THEN the test fails, and the reason names the file and the problem
        assert status == TestStatus.FAIL
        assert "fastq1.fastq:" in test.status_reason
        assert "NameValidator: missing @ prefix" in test.status_reason
        # AND the metrics show which file failed, and its errors
        good, bad = test.metrics["fq_lint"]["files"]
        assert good["status"] == "pass"
        assert bad["fname"] == "fastq1.fastq"
        assert bad["status"] == "fail"
        assert bad["n_errors"] == len(bad["errors"]) > 0

    def test_that_a_truncated_compressed_fastq_file_fails(
        self, get_data: Callable[[str], Path], mocker: MockerFixture
    ) -> None:
        # GIVEN an fq lint test with a gzipped FASTQ file that is truncated
        gz_path = get_data("test_fastq_files/good_R1.fastq.gz")
        truncated_path = self.tmp_path / "truncated.fastq.gz"
        truncated_path.write_bytes(gz_path.read_bytes()[:2000])
        truncated_file = File(truncated_path.as_posix(), FASTQ_METADATA)
        test = FqLintTest(SingleTarget([truncated_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [truncated_path], mocker)
        # THEN the test fails, not errors, because the file is bad
        assert status == TestStatus.FAIL
        assert "fq lint could not parse the file" in test.status_reason
        # AND the metrics show that fq lint did not get to its summary
        files = test.metrics["fq_lint"]["files"]
        assert files[0]["status"] == "fail"
        assert files[0]["records"] is None

    def test_that_a_file_that_is_missing_in_the_container_is_an_error(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN an fq lint test with a pair of FASTQ files
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        _, r2_file = self.get_fastq("good_R2.fastq")
        test = FqLintTest(PairedTarget([r1_file, r2_file]))
        # WHEN I run the test in its container with only the first file
        status = self.run_test(test, [r1_path], mocker)
        # THEN the status is error, not failed, and there are no metrics
        assert status == TestStatus.ERROR
        assert "good_R2.fastq: file not found or not readable" in test.status_reason
        assert test.metrics == {}


@docker_enabled_test
class TestKraken2QcTest(FastqContainerTests):
    """Run Kraken2QcTest in its real container, and interpret the real outputs.

    The reads in test_fastq_files are random bases, so Kraken2 classifies
    none of them, and top_species is empty. The species are only metrics,
    so this does not make the test fail. The image is large (about 16 GB),
    and Kraken2 loads its database (about 8 GB) into memory for each run.
    """

    container = KRAKEN2_QC_CONTAINER

    def test_that_a_good_fastq_file_passes(self, mocker: MockerFixture) -> None:
        # GIVEN a Kraken2 test with one valid FASTQ file
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        test = Kraken2QcTest(SingleTarget([r1_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [r1_path], mocker)
        # THEN the test passes
        assert status == TestStatus.PASS
        # AND the metrics show that Kraken2 read every read
        files = test.metrics["kraken2_qc"]["files"]
        assert files == [
            {
                "fname": "good_R1.fastq",
                "n_reads": 1000,
                "classified_pct": 0.0,
                "unclassified_pct": 100.0,
                "top_species": [],
            }
        ]

    def test_that_a_good_compressed_fastq_file_passes(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a Kraken2 test with one valid gzipped FASTQ file
        gz_path, gz_file = self.get_fastq("good_R1.fastq.gz")
        test = Kraken2QcTest(SingleTarget([gz_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [gz_path], mocker)
        # THEN the test passes, and Kraken2 read every read in the file
        assert status == TestStatus.PASS
        files = test.metrics["kraken2_qc"]["files"]
        assert files[0]["fname"] == "good_R1.fastq.gz"
        assert files[0]["n_reads"] == 1000

    def test_that_a_good_fastq_pair_passes(self, mocker: MockerFixture) -> None:
        # GIVEN a Kraken2 test with a pair of valid FASTQ files
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        r2_path, r2_file = self.get_fastq("good_R2.fastq")
        test = Kraken2QcTest(PairedTarget([r1_file, r2_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [r1_path, r2_path], mocker)
        # THEN the test passes, and the metrics hold each file
        assert status == TestStatus.PASS
        files = test.metrics["kraken2_qc"]["files"]
        assert [file["fname"] for file in files] == ["good_R1.fastq", "good_R2.fastq"]
        assert [file["n_reads"] for file in files] == [1000, 1000]

    def test_that_a_file_with_a_failed_fastqc_module_passes(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a Kraken2 test with a FASTQ file of identical poly-A reads
        path, file = self.get_fastq("failed_modules.fastq")
        test = Kraken2QcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test passes, because the species are only metrics
        assert status == TestStatus.PASS
        assert test.metrics["kraken2_qc"]["files"][0]["n_reads"] == 1000

    def test_that_a_file_that_is_not_fastq_fails(
        self, test_targets: dict[str, SingleTarget], mocker: MockerFixture
    ) -> None:
        # GIVEN a Kraken2 test with a text file
        target = test_targets["good_txt"]
        test = Kraken2QcTest(target)
        # WHEN I run the test in its container
        status = self.run_test(test, [Path(target.file.url)], mocker)
        # THEN the test fails, because Kraken2 could not process the file
        assert status == TestStatus.FAIL
        assert "test.txt: Kraken2 could not process the file" in test.status_reason
        # AND the metrics hold the error for the file
        files = test.metrics["kraken2_qc"]["files"]
        assert files[0]["fname"] == "test.txt"
        assert "error" in files[0]

    def test_that_a_truncated_compressed_fastq_file_fails(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a Kraken2 test with a gzipped FASTQ file that is truncated
        gz_path = self.get_data("test_fastq_files/good_R1.fastq.gz")
        truncated_path = self.tmp_path / "truncated.fastq.gz"
        truncated_path.write_bytes(gz_path.read_bytes()[:2000])
        truncated_file = File(truncated_path.as_posix(), FASTQ_METADATA)
        test = Kraken2QcTest(SingleTarget([truncated_file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [truncated_path], mocker)
        # THEN the test fails, not errors, because gzip could not read the
        # file (Kraken2 alone classifies the reads before the break)
        assert status == TestStatus.FAIL
        assert "gzip could not read truncated.fastq.gz" in test.status_reason
        # AND the metrics hold the error for the file
        files = test.metrics["kraken2_qc"]["files"]
        assert files[0]["fname"] == "truncated.fastq.gz"
        assert "error" in files[0]

    def test_that_a_file_that_is_missing_in_the_container_is_an_error(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a Kraken2 test with a pair of FASTQ files
        r1_path, r1_file = self.get_fastq("good_R1.fastq")
        _, r2_file = self.get_fastq("good_R2.fastq")
        test = Kraken2QcTest(PairedTarget([r1_file, r2_file]))
        # WHEN I run the test in its container with only the first file
        status = self.run_test(test, [r1_path], mocker)
        # THEN the status is error, not failed, and there are no metrics
        assert status == TestStatus.ERROR
        assert "good_R2.fastq: file not found or not readable" in test.status_reason
        assert test.metrics == {}


@docker_enabled_test
class TestMatrixContentQcTest(FastqContainerTests):
    """Run MatrixContentQcTest in its real container, and interpret the outputs.

    The shared helpers are not specific to FASTQ, except get_fastq. The
    archives come from tests/data/test_cellranger_files. See the README
    there for each archive and its matrix.
    """

    container = MATRIX_CONTENT_QC_CONTAINER

    def get_archive(self, filename: str) -> tuple[Path, File]:
        """Get the path and the File of a sample in test_cellranger_files."""
        path = self.get_data(f"test_cellranger_files/{filename}")
        return path, File(path.as_posix(), MATRIX_METADATA)

    def test_that_a_good_matrix_archive_passes(self, mocker: MockerFixture) -> None:
        # GIVEN a matrix test with an archive of a good matrix
        path, file = self.get_archive("good.tar.gz")
        test = MatrixContentQcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test passes
        assert status == TestStatus.PASS
        # AND the metrics hold the numbers of the matrix
        assert test.metrics["matrix_content_qc"] == {
            "n_barcodes": 3,
            "n_features": 3,
            "shape": [3, 3],
            "nnz": 4,
            "n_nonempty_barcodes": 2,
            "n_empty_barcodes": 1,
            "frac_empty": pytest.approx(1 / 3),
            "median_umi_per_cell": 7.0,
            "median_genes_per_cell": 2.0,
            "median_mito_fraction": pytest.approx(0.1),
        }

    def test_that_gzipped_members_in_a_folder_with_genes_tsv_pass(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a matrix test with an uncompressed archive whose members are
        # gzipped, in a folder, with the CellRanger v2 name genes.tsv
        path, file = self.get_archive("good_v2_gzipped_members.tar")
        test = MatrixContentQcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test passes, and the container found the three members
        assert status == TestStatus.PASS
        metrics = test.metrics["matrix_content_qc"]
        assert metrics["shape"] == [3, 3]
        assert metrics["n_nonempty_barcodes"] == 2

    def test_that_a_matrix_with_no_mitochondrial_gene_passes(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a matrix test with an archive whose features have no MT- gene
        path, file = self.get_archive("no_mito_gene.tar.gz")
        test = MatrixContentQcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test passes, and the mitochondrial fraction is null
        assert status == TestStatus.PASS
        metrics = test.metrics["matrix_content_qc"]
        assert metrics["median_mito_fraction"] is None
        assert "mito_fraction_error" not in metrics

    def test_that_an_archive_with_a_missing_member_fails(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a matrix test with an archive that has no matrix.mtx
        path, file = self.get_archive("missing_matrix.tar.gz")
        test = MatrixContentQcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test fails, and the reason names the missing member
        assert status == TestStatus.FAIL
        assert "not a usable matrix archive" in test.status_reason
        assert "missing ['matrix']" in test.status_reason
        # AND there are no metrics, because stdout is empty
        assert test.metrics == {}

    def test_that_an_archive_with_two_matrices_fails(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a matrix test with an archive that holds a raw and a filtered
        # matrix
        path, file = self.get_archive("raw_and_filtered.tar.gz")
        test = MatrixContentQcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test fails, and the reason names the duplicated members
        assert status == TestStatus.FAIL
        assert "more than one file for" in test.status_reason
        assert "raw/matrix.mtx" in test.status_reason
        assert test.metrics == {}

    def test_that_a_file_that_is_not_an_archive_fails(
        self, test_targets: dict[str, SingleTarget], mocker: MockerFixture
    ) -> None:
        # GIVEN a matrix test with a text file
        target = test_targets["good_txt"]
        test = MatrixContentQcTest(target)
        # WHEN I run the test in its container
        status = self.run_test(test, [Path(target.file.url)], mocker)
        # THEN the test fails, because the file is not a tar archive
        assert status == TestStatus.FAIL
        assert "test.txt: not a usable matrix archive" in test.status_reason
        assert test.metrics == {}

    def test_that_a_matrix_that_cannot_be_parsed_fails(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a matrix test with an archive whose matrix.mtx is not a
        # Matrix Market file
        path, file = self.get_archive("unparseable_matrix.tar.gz")
        test = MatrixContentQcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test fails, not errors, because the file is bad
        assert status == TestStatus.FAIL
        assert (
            "unparseable_matrix.tar.gz: Could not parse matrix.mtx"
            in test.status_reason
        )
        # AND there are no metrics, because the container wrote an empty object
        assert test.metrics == {}

    def test_that_a_matrix_with_no_counts_fails_and_keeps_the_metrics(
        self, mocker: MockerFixture
    ) -> None:
        # GIVEN a matrix test with an archive of a matrix where no barcode has
        # counts
        path, file = self.get_archive("no_counts.tar.gz")
        test = MatrixContentQcTest(SingleTarget([file]))
        # WHEN I run the test in its container
        status = self.run_test(test, [path], mocker)
        # THEN the test fails, and the reason says that no barcode has counts
        assert status == TestStatus.FAIL
        assert "no barcode has any counts" in test.status_reason
        # AND the metrics are kept
        metrics = test.metrics["matrix_content_qc"]
        assert metrics["n_nonempty_barcodes"] == 0
        assert metrics["n_empty_barcodes"] == 3
        assert metrics["frac_empty"] == 1.0

    def test_that_a_file_that_is_missing_in_the_container_is_an_error(
        self, test_targets: dict[str, SingleTarget], mocker: MockerFixture
    ) -> None:
        # GIVEN a matrix test with one archive
        _, file = self.get_archive("good.tar.gz")
        test = MatrixContentQcTest(SingleTarget([file]))
        # WHEN I run the test in its container with another file only
        other_path = Path(test_targets["good_txt"].file.url)
        status = self.run_test(test, [other_path], mocker)
        # THEN the status is error, not failed, and there are no metrics
        assert status == TestStatus.ERROR
        assert "good.tar.gz: file not found" in test.status_reason
        assert test.metrics == {}
