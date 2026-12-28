import app.CustomSource;

class E {
    @CustomSource("cases")
    void test(int n) {
        assert n > 0;
    }

    private static int[] cases() {
        return new int[]{0};
    }
}
