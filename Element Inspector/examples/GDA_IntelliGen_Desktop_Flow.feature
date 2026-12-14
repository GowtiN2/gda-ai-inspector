Feature: Invoiso customer management

  Scenario: Sign in, create a customer, and delete the test customer
    Given user launches Invoiso application
      | C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Invoiso.lnk |
    When user verifies the welcome back screen
      | Welcome back |
    And user enters username in the username field
      | REPLACE_WITH_TEST_USERNAME |
    And user enters password in the password field
      | REPLACE_WITH_TEST_PASSWORD |
    And user clicks Sign-in button
    Then user verifies Home page
      | Home |
    And user clicks customer side menu button
    And user clicks New customer button
    And user enters all the required fields
      | field   | value                    |
      | Name    | IntelliGen Sample Customer |
      | Phone   | REPLACE_WITH_TEST_PHONE   |
      | Address | REPLACE_WITH_TEST_ADDRESS |
    And user clicks Save customer button
    And user clicks delete button
